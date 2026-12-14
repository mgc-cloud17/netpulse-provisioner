# Phase 0 Technical Research: NetPulse-Provisioner

**Feature**: `001-vlan-self-service-portal`  
**Date**: 2026-12-05  
**Constitution Version**: 1.0.0

Este documento consolida las decisiones técnicas y la investigación de mejores prácticas que resuelven el contexto técnico antes del diseño detallado de Fase 1 (`data-model.md`, `contracts/` y `quickstart.md`).

---

## 1. NetBox v4.1 en Modo Ligero y Contrato de API IPAM

- **Decision**: Usar la imagen oficial `netboxcommunity/netbox:v4.1-3.0.2` con `netbox-db` (`postgres:16-alpine`) y `netbox-redis` (`redis:7-alpine`), configurada con `WORKERS=1`, `GRANIAN_WORKERS=1`, `HOUSEKEEPING_INTERVAL=0`, `SKIP_SUPERUSER=false` (token determinista vía `SUPERUSER_API_TOKEN` inyectado desde `.env`) y **sin contenedor separado `netbox-worker` (RQ)** para la pila de desarrollo local.
- **Rationale**:
  - Las operaciones requeridas por NetPulse-Provisioner son llamadas REST síncronas al módulo IPAM (`VLANGroup`, `available-vlans`, `Prefix`, `available-prefixes`, `DELETE`), las cuales se atienden directamente en el proceso HTTP (Granian) de NetBox sin depender de colas RQ en segundo plano.
  - Omitir el contenedor `netbox-worker` y fijar 1 único worker HTTP ahorra ~350–500 MB de RAM local, cumpliendo el Principio V de la constitución.
  - En NetBox v4.1+, el modelo `VLANGroup` eliminó los campos legacy `min_vid` y `max_vid` y exige `"vid_ranges": [[100, 999]]`. Documentar este cambio evita errores de validación HTTP 400 al ejecutar `bootstrap_netbox.sh`.
  - El uso de los endpoints nativos `POST /api/ipam/vlan-groups/{id}/available-vlans/` y `POST /api/ipam/prefixes/{id}/available-prefixes/` delega la selección atómica del siguiente recurso libre a NetBox, reduciendo colisiones.
- **Alternatives considered**:
  - Desplegar `netbox-worker` + `netbox-housekeeping` completos: descartado por consumo de RAM adicional innecesario en entorno local.
  - Usar NetBox v3.x (`min_vid`/`max_vid`): descartado por obsolescencia frente a v4.1.

---

## 2. Control de Concurrencia y Rollback Compensatorio en FastAPI + PostgreSQL 16

- **Decision**: Combinar transacciones asíncronas con `SQLAlchemy 2.0` (`asyncpg`) + `Alembic`, bloqueo consultivo de PostgreSQL (`pg_advisory_xact_lock` / `pg_advisory_lock`) durante la fase `VALIDATING` para serializar validación de cuotas y reserva en NetBox, y ejecución en segundo plano con `asyncio.create_task` + `asyncio.to_thread` invocando `ansible-runner` con timeout estricto (`asyncio.wait_for`).
- **Rationale**:
  - Un advisory lock en `app-db` durante `VALIDATING` elimina condiciones de carrera tanto en la verificación de cuotas por usuario/tenant como en reservas simultáneas hacia NetBox, sin requerir un broker adicional (Celery/RabbitMQ) que aumentaría el consumo de RAM.
  - Si falla la reserva del prefijo tras crear la VLAN, o si `ansible-runner` finaliza con `rc != 0` o timeout, `ProvisionerService` ejecuta compensación en orden inverso (elimina prefijo en NetBox -> elimina VLAN en NetBox) y persiste `rollback_status` (`NOT_NEEDED`, `COMPLETED`, `ROLLBACK_FAILED`).
  - Todas las transiciones de estado pasan por un guard centralizado que valida la matriz permitida y escribe atómicamente el nuevo estado en `provisioning_requests` junto con el registro inmutable en `state_transition_audits`.
- **Alternatives considered**:
  - Celery + Redis propio para el backend: descartado por complejidad operativa y consumo extra de memoria RAM frente al Principio V.
  - Sin bloqueo de concurrencia en `VALIDATING`: descartado por riesgo de sobrepasar cuotas o colisiones concurrentes.

---

## 3. Idempotencia de Ansible sobre `target-edge-node` (`NET_ADMIN` + Mínimo Privilegio)

- **Decision**: Construir `target-edge-node` sobre `ubuntu:24.04` minimal con `openssh-server`, `iproute2`, `iptables`, `sudo` y `python3` (requerido por módulos Ansible), ejecutando `sshd` con `PasswordAuthentication no` y `PermitRootLogin no`, un usuario no-root `netops` con llave pública SSH montada por volumen de solo lectura y regla `sudoers` restringida únicamente a `/usr/sbin/ip` y `/usr/sbin/iptables`, más `cap_add: ["NET_ADMIN"]` en `docker-compose.yml` (sin `privileged: true`).
- **Rationale**:
  - `ubuntu:24.04` incluye `python3` y soporte consistente de `iproute2`/`iptables` requerido por los módulos estándar de Ansible (`ansible.builtin.iptables`, `ansible.builtin.command`) con menor fricción que Alpine/musl.
  - Para garantizar idempotencia estricta (Principio I):
    - Subinterfaz `eth0.<vlan_id>`: verificar existencia con `ip link show dev eth0.<vlan_id>` (`failed_when: false`, `changed_when: false`); crear solo si no existe; activar estado `up` solo si no está `UP`; asignar IP gateway solo si no está configurada (`ip -o -4 addr show dev eth0.<vlan_id>`).
    - Reglas de firewall: usar `ansible.builtin.iptables` (con `state: present` en `provision_vlan.yml` y `state: absent` en `deprovision_vlan.yml`) etiquetadas con `comment: "netpulse-vlan-{{ vlan_id }}"` para impedir duplicación y permitir limpieza exacta.
    - Desaprovisionamiento: eliminar primero las reglas `iptables` (`state: absent`) y luego borrar `eth0.<vlan_id>` únicamente si existe (`ip link del dev eth0.<vlan_id>`), convergiendo sin error cuando ya fue limpiada.
  - Las llaves SSH se generan localmente en una ruta excluida en `.gitignore` (`ansible/.ssh/`) y se montan por volumen en solo lectura (`:ro`) en `backend` y `target-edge-node`, cumpliendo cero secretos en el repositorio (Principio III).
- **Alternatives considered**:
  - Contenedor `privileged: true`: rechazado por violar el principio de mínimo privilegio (Principio III).
  - Alpine Linux para `target-edge-node`: viable pero menos ergonómico con `ansible.builtin.iptables` y `python3` estándar; Ubuntu 24.04 minimal mantiene bajo peso (~120 MB) y compatibilidad total con `ansible-lint`.
  - Comandos `shell` imperativos con `iptables -A`: rechazado por no ser idempotente y violar `ansible-lint`.

---

## 4. Seguridad Zero-Trust: Autenticación JWT (`PyJWT`), Hashing y RBAC

- **Decision**: Usar `PyJWT` (HS256 con secreto `JWT_SECRET_KEY` de ≥32 caracteres desde `.env`, expiración configurable `JWT_EXPIRE_MINUTES=60`), contraseñas hasheadas con `pwdlib`/`bcrypt`, y dependencias FastAPI de autorización (`get_current_user`, `require_role("sre_admin")`).
- **Rationale**:
  - `PyJWT` cumple explícitamente el Principio III de la constitución.
  - Los claims mínimos del JWT son `sub` (user_id), `username`, `role` (`developer` | `sre_admin`), `iat`, `exp` y `jti`; el backend valida firma, expiración y estado activo del usuario.
  - Las cuentas iniciales (`developer` y `sre_admin`) se siembran al arranque mediante variables de entorno (`SEED_DEVELOPER_PASSWORD`, `SEED_ADMIN_PASSWORD`) sin contraseñas hardcodeadas en código ni migraciones.
- **Alternatives considered**:
  - `python-jose`: descartado por falta de mantenimiento y porque la constitución exige explícitamente `PyJWT`.

---

## 5. Observabilidad Nativa: Logs JSON con `request_id` y Métricas Prometheus

- **Decision**: Implementar un middleware HTTP en FastAPI que lee o genera un `request_id` (UUIDv4), lo inyecta en `contextvars.ContextVar` (propagándolo automáticamente a todos los logs JSON del backend, llamadas `httpx` hacia NetBox, registros de auditoría en PostgreSQL y metadatos de `ansible-runner`), lo devuelve en la cabecera `X-Request-ID` y usa un formateador JSON estándar sobre `logging`. Instrumentar `GET /metrics` con `prometheus-client` (`Histogram` `netpulse_provisioning_duration_seconds`, `Counter` `netpulse_requests_total{status, role}`, `Counter` `netpulse_iac_failures_total{playbook, reason}`).
- **Rationale**:
  - `contextvars` es seguro para concurrencia asíncrona en FastAPI y garantiza 100% de correlación sin pasar manualmente el `request_id` en cada llamada de log.
  - Cumple textualmente el Principio IV de la constitución y permite pruebas deterministas con `pytest`.
- **Alternatives considered**:
  - OpenTelemetry Collector adicional en Docker Compose: descartado en v1 para mantener bajo consumo de RAM (Principio V).

---

## 6. Portal Web Zero-Build (`frontend/`)

- **Decision**: Servir `frontend/index.html` y `frontend/app.js` como archivos estáticos desde el propio servicio FastAPI usando HTML5 semántico, Tailwind CSS vía CDN y Vanilla JavaScript (`fetch` + polling adaptativo cada 3 segundos mientras existan solicitudes en estados transitorios `PENDING`, `VALIDATING`, `PROVISIONING` o `DEPROVISIONING`).
- **Rationale**:
  - Arquitectura *zero-build*: cero contenedores Node/Nginx adicionales, cero sobrecarga de RAM y despliegue instantáneo junto al backend.
  - El polling adaptativo (activo cada 3s cuando hay trabajos en curso, detenido al expirar JWT con redirección a login) cumple `SC-007` (<5s sin recarga manual) y los Edge Cases de sesión expirada.
- **Alternatives considered**:
  - SPA React/Vite en contenedor separado: descartado por requerir paso de build y mayor consumo de memoria y complejidad en CI.

---

## 7. Scripts Operativos Defensivos y Calidad Automatizada (CI)

- **Decision**:
  - Scripts en `/scripts/` con `#!/usr/bin/env bash` y `set -euo pipefail`:
    - `bootstrap_netbox.sh`: espera disponibilidad de NetBox, valida/crea idempotentemente el VLAN Group (`netpulse-vlans`, `vid_ranges: [[100, 999]]`) y el prefijo padre (`10.50.0.0/16`) usando `NETBOX_URL` y `NETBOX_TOKEN` desde `.env`.
    - `healthcheck.sh`: verifica contenedores activos, `GET /api/v1/health`, `GET /metrics`, conectividad de NetBox y disponibilidad SSH de `target-edge-node`.
    - `backup_audit.sh`: ejecuta `pg_dump` comprimido contra `app-db` con timestamp UTC y política de retención/rotación configurable.
  - GitHub Actions (`.github/workflows/ci.yml`) con jobs obligatorios: `ruff check` + `ruff format --check`, `ansible-lint`, `pytest` + `pytest-asyncio` (con `respx` / `unittest.mock` para NetBox y `ansible-runner`), y `docker compose build`.
- **Rationale**: Garantiza cumplimiento literal de los Principios IV y V desde la primera iteración.
