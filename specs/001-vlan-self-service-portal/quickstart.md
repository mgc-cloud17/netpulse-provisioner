# Quickstart & Validation Guide: NetPulse-Provisioner

**Feature**: `001-vlan-self-service-portal`  
**Date**: 2026-12-05  
**References**: [spec.md](./spec.md) · [data-model.md](./data-model.md) · [openapi.yaml](./contracts/openapi.yaml) · [iac-and-netbox-contracts.md](./contracts/iac-and-netbox-contracts.md)

Esta guía describe los pasos reproducibles para levantar la pila contenerizada en local, inicializar NetBox como fuente de verdad, validar los flujos funcionales de extremo a extremo (US1–US5) y ejecutar las compuertas locales de CI.

---

## 1. Prerrequisitos

- **Docker Engine** y **Docker Compose v2** (`docker compose version`)
- **Bash 5+** (Linux/macOS o Git Bash/WSL2 en Windows) y `curl` / `jq` / `ssh-keygen`
- **Python 3.12+** (para ejecutar linters y suite `pytest` local)
- **Memoria RAM libre recomendada**: ~2.0 GB para operar cómodamente los 6 contenedores de la pila

---

## 2. Preparación de Secretos y Llaves Locales (Zero-Trust)

1. Copiar la plantilla de variables de entorno (nunca versionar `.env`):
   ```bash
   cp .env.example .env
   ```
2. Editar `.env` asignando valores locales seguros (mínimo 32 caracteres para `JWT_SECRET_KEY`, token de `NETBOX_TOKEN` coincidente con `SUPERUSER_API_TOKEN`, contraseñas de `app-db`, `netbox-db`, `SEED_DEVELOPER_PASSWORD` y `SEED_ADMIN_PASSWORD`).
3. Generar el par de llaves SSH efímero para la comunicación Ansible -> `target-edge-node` (directorio excluido en `.gitignore`):
   ```bash
   mkdir -p ansible/.ssh
   ssh-keygen -t ed25519 -N "" -f ansible/.ssh/id_ed25519 -C "netpulse-ansible"
   chmod 600 ansible/.ssh/id_ed25519
   ```

---

## 3. Arranque de la Pila, Bootstrap y Verificación de Salud

1. Construir e iniciar los contenedores:
   ```bash
   docker compose up -d --build
   ```
2. Inicializar de forma idempotente el VLAN Group (`100–999`) y el prefijo padre (`10.50.0.0/16`) en NetBox v4.1:
   ```bash
   ./scripts/bootstrap_netbox.sh
   ```
   **Resultado esperado**: Código de salida `0`; VLAN Group `netpulse-vlans` (`vid_ranges: [[100, 999]]`) y prefijo `10.50.0.0/16` activos en NetBox.
3. Verificar salud integral de la pila (`backend`, `app-db`, `netbox`, `target-edge-node` y `/metrics`):
   ```bash
   ./scripts/healthcheck.sh
   ```
4. Verificar consumo real de memoria RAM en local:
   ```bash
   docker stats --no-stream
   ```
   **Resultado esperado**: Consumo agregado dentro del presupuesto local (~1.2–1.6 GB).

---

## 4. Escenarios de Validación End-to-End

### Escenario A — Aprovisionamiento Self-Service (`US1`)

1. Autenticarse como `developer` vía `POST /api/v1/auth/login` (ver [openapi.yaml](./contracts/openapi.yaml)) y guardar el `access_token`.
2. Enviar una solicitud `/24` y otra `/26` vía `POST /api/v1/requests`:
   - `{"tenant": "payments", "environment": "dev", "description": "Microservicio checkout", "subnet_size": 24}`
   - Respuesta esperada: HTTP `202 Accepted` con `request_id` único y `status: "PENDING"`.
3. Consultar `GET /api/v1/requests/{request_id}` hasta observar la secuencia `PENDING -> VALIDATING -> PROVISIONING -> COMPLETED`, con `vlan_id` en `[100, 999]`, `ip_prefix` dentro de `10.50.0.0/16` y `gateway_ip` igual a la primera IP útil.
4. Confirmar la materialización real en `target-edge-node`:
   ```bash
   docker compose exec target-edge-node ip -br addr show
   docker compose exec target-edge-node iptables -S
   ```
   **Resultado esperado**: Subinterfaz `eth0.<vlan_id>` en estado `UP` con `<gateway_ip>/<prefix_length>` y reglas etiquetadas `netpulse-vlan-<vlan_id>`.

### Escenario B — Aislamiento RBAC y Auditoría SRE (`US2`)

1. Sin cabecera `Authorization` (o con JWT manipulado): `GET /api/v1/requests` retorna `401 Unauthorized`.
2. Como `developer`, intentar acceder a `GET /api/v1/audit`, `POST /api/v1/requests/{request_id}/deprovision` o a un `request_id` creado por otro usuario: responde `403 Forbidden`.
3. Autenticarse como `sre_admin` y consultar `GET /api/v1/requests` y `GET /api/v1/audit`: retorna inventario global y todas las transiciones con `actor_username`, `actor_role`, recursos y timestamps UTC.

### Escenario C — Idempotencia y Rollback Compensatorio (`US3`)

1. **Idempotencia**: Ejecutar `provision_vlan.yml` una segunda vez con los mismos parámetros (`vlan_id`, `ip_prefix`, `gateway_ip`) contra `target-edge-node`.
   - **Resultado esperado**: `rc == 0`, `changed=0` (sin duplicar `eth0.<vlan_id>` ni reglas `iptables`).
2. **Rollback ante fallo**: Simular un fallo (ej. parámetro inválido o nodo inalcanzable temporalmente) y enviar una solicitud.
   - **Resultado esperado**: Estado final `FAILED`, `error_message` y `stdout`/`stderr` persistidos en `app-db`, `rollback_status: "COMPLETED"` y **0 VLANs/prefijos huérfanos** en NetBox.

### Escenario D — Desaprovisionamiento Controlado (`US4`)

1. Como `sre_admin`, invocar `POST /api/v1/requests/{request_id}/deprovision` sobre la solicitud `COMPLETED` del Escenario A.
2. Consultar `GET /api/v1/requests/{request_id}` hasta alcanzar `DEPROVISIONED`.
3. Verificar en `target-edge-node` (`ip -br addr show` e `iptables -S`) que `eth0.<vlan_id>` y sus reglas fueron eliminadas, y en NetBox que la VLAN y el prefijo quedaron liberados mientras el historial en `state_transition_audits` permanece intacto.

### Escenario E — Portal Web, Observabilidad y Respaldo (`US5`)

1. Abrir `http://localhost:8000/` en el navegador, iniciar sesión como `developer` y luego como `sre_admin`.
2. Enviar una solicitud desde el formulario, verificar el refresco automático de la tabla (`<= 5s` sin recargar) y abrir el modal de logs de `ansible-runner` en 1 clic.
3. Inspeccionar logs estructurados JSON correlacionados y métricas Prometheus:
   ```bash
   docker compose logs --tail=30 backend
   curl -s http://localhost:8000/metrics | grep netpulse_
   ```
4. Probar el respaldo de auditoría con retención:
   ```bash
   ./scripts/backup_audit.sh
   ```

---

## 5. Validación de Calidad Local (Espejo de CI)

Antes de abrir Pull Request o integrar cambios, ejecutar las mismas compuertas definidas en `.github/workflows/ci.yml`:

```bash
ruff check backend tests
ruff format --check backend tests
ansible-lint ansible/playbooks/
pytest -v
docker compose build
```
