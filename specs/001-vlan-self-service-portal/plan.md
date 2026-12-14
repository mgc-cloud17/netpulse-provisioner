# Implementation Plan: NetPulse-Provisioner — Portal de Aprovisionamiento Self-Service & IaC

**Branch**: `001-vlan-self-service-portal` | **Date**: 2026-12-05 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/001-vlan-self-service-portal/spec.md` and ratified Constitution v1.0.0 (`.specify/memory/constitution.md`).

## Summary

**NetPulse-Provisioner** implementa un portal self-service y motor de automatización IaC para el aprovisionamiento y desaprovisionamiento idempotente de VLANs (`100–999`) y subredes (`/24` y `/26` dentro de `10.50.0.0/16`). La arquitectura combina un backend asíncrono en **FastAPI** con persistencia estricta en **PostgreSQL 16** (`app-db`), **NetBox v4.1** en modo ligero como fuente de verdad IPAM/VLAN, ejecución en segundo plano mediante **ansible-runner** sobre un nodo Linux de borde con privilegios mínimos (`target-edge-node` con `cap_add: ["NET_ADMIN"]`), un portal web *zero-build* servido por el propio backend, observabilidad nativa (`request_id` en logs JSON y `GET /metrics` Prometheus) y rollback compensatorio automático ante cualquier fallo de validación o ejecución.

## Technical Context

**Language/Version**: Python 3.12 (backend y pruebas), Bash 5+ (`scripts/`), YAML/Ansible (`ansible-core` 2.17+ vía `ansible-runner`), HTML5 / Vanilla JS (`frontend/`).

**Primary Dependencies**: FastAPI, Uvicorn, SQLAlchemy 2.0 (`asyncpg`), Alembic, Pydantic v2 (`pydantic-settings`), `PyJWT`, `pwdlib` (`bcrypt`), `httpx`, `ansible-runner`, `prometheus-client`, Tailwind CSS (CDN).

**Storage**: PostgreSQL 16 (`app-db`, imagen `postgres:16-alpine`) para usuarios, solicitudes, auditoría inmutable de transiciones, logs de ejecución y asignaciones de red; NetBox v4.1 (`netbox-db` PostgreSQL 16 + `netbox-redis` Redis 7) como fuente de verdad IPAM/VLAN.

**Testing**: `pytest`, `pytest-asyncio`, `httpx.AsyncClient` (`ASGITransport`), `respx` / `unittest.mock` (mocks deterministas de NetBox y `ansible-runner`), `ruff` y `ansible-lint`.

**Target Platform**: Pila contenerizada reproducible en Linux/Docker Compose (`linux/amd64` y `linux/arm64`) para desarrollo local y validación en GitHub Actions.

**Project Type**: Web service + Portal Self-Service *zero-build* + Motor de automatización IaC.

**Performance Goals**: Aprovisionamiento y desaprovisionamiento extremo a extremo `< 2 min` (`SC-001`, `SC-006`); refresco automático del portal `<= 5 s` (`SC-007`); consulta de auditoría por `request_id` `< 5 s` (`SC-005`).

**Constraints**: Consumo acotado de RAM en desarrollo local (~1.2–1.6 GB en toda la pila mediante límites explícitos de memoria y NetBox con `WORKERS=1`, `GRANIAN_WORKERS=1`, `HOUSEKEEPING_INTERVAL=0` y sin contenedor separado `netbox-worker`); Zero-Trust obligatorio (`PyJWT`, mínimo privilegio en contenedores, cero secretos en Git); scripts Bash defensivos con `set -euo pipefail`.

**Scale/Scope**: Rango VLAN `100–999`, prefijo padre `10.50.0.0/16` (`/24` o `/26`), un nodo destino (`target-edge-node`) y dos roles RBAC (`developer` y `sre_admin`).

## Constitution Check

*GATE: Evaluated Pre-Design (before Phase 0) and Re-evaluated Post-Design (after Phase 1 `data-model.md`, `contracts/` and `quickstart.md`).*

| Principio Constitucional (v1.0.0) | Verificación Pre-Diseño | Verificación Post-Diseño (Fase 1) | Estado |
|-----------------------------------|-------------------------|-----------------------------------|--------|
| **I. Idempotencia Total IaC** (`provision_vlan.yml`, `deprovision_vlan.yml`, `eth0.<vlan_id>`, reglas firewall) | Se planifican comprobaciones previas de interfaz/IP y uso declarativo de `ansible.builtin.iptables` con etiquetas únicas por VLAN. | Especificado en [iac-and-netbox-contracts.md](./contracts/iac-and-netbox-contracts.md) (verificación previa con `ip link`/`ip addr`, módulo `iptables` con comentario `netpulse-vlan-<vlan_id>` y orden inverso idempotente en baja). | **PASS** |
| **II. Persistencia Estricta, Trazabilidad y Auditoría** (`PENDING -> VALIDATING -> PROVISIONING -> COMPLETED \| FAILED`, logs, UTC, rollback) | Se planifica PostgreSQL dedicado (`app-db`), tabla append-only de transiciones, almacenamiento de `stdout`/`stderr` y rollback compensatorio. | Modelado en [data-model.md](./data-model.md) (`provisioning_requests`, `state_transition_audits`, `execution_logs`, `network_allocations`, matriz estricta de transiciones y `pg_advisory_lock`) y [iac-and-netbox-contracts.md](./contracts/iac-and-netbox-contracts.md) (orden de rollback en NetBox). | **PASS** |
| **III. Seguridad Zero-Trust** (`PyJWT`, RBAC `developer`/`sre_admin`, cero secretos en repo, mínimo privilegio) | Se planifica JWT con `PyJWT`, dependencias RBAC por endpoint, `.env` en `.gitignore`, `.env.example`, llaves SSH montadas `:ro` y `NET_ADMIN` acotado. | Validado en [openapi.yaml](./contracts/openapi.yaml) (`BearerAuth`, reglas RBAC explícitas con `401`/`403` en cada ruta), [research.md](./research.md) (`netops` no-root con `sudoers` acotado a `ip`/`iptables`) y [quickstart.md](./quickstart.md) (generación local de llaves fuera de Git). | **PASS** |
| **IV. Observabilidad Nativa y Resiliencia Operativa** (JSON logs + `request_id`, `GET /metrics`, scripts `set -euo pipefail`) | Se planifica middleware `ContextVar` para `request_id`, `prometheus-client` en `GET /metrics` y 3 scripts Bash defensivos en `/scripts`. | Validado en [openapi.yaml](./contracts/openapi.yaml) (`X-Request-ID` en respuestas/errores y contrato de métricas `netpulse_*`), [research.md](./research.md) y [quickstart.md](./quickstart.md). | **PASS** |
| **V. Eficiencia Local y Calidad Automatizada (CI)** (`docker-compose.yml` ligero, `ruff`, `ansible-lint`, `pytest` con mocks, build Docker) | Se planifica NetBox v4.1 single-worker sin RQ worker separado, frontend *zero-build* y pipeline GitHub Actions completo. | Confirmado en Topología y Presupuesto de RAM (~1.2–1.6 GB) más compuertas CI detalladas en [quickstart.md](./quickstart.md). | **PASS** |

**Gate Result**: **PASS** (0 violaciones pre-diseño y post-diseño).

## Project Structure

### Documentation (this feature)

```text
specs/001-vlan-self-service-portal/
├── plan.md                              # Este archivo (plan técnico)
├── research.md                          # Decisiones técnicas y mejores prácticas (Fase 0)
├── data-model.md                        # Esquema PostgreSQL 16 y máquina de estados (Fase 1)
├── quickstart.md                        # Guía ejecutable de validación end-to-end (Fase 1)
├── contracts/
│   ├── openapi.yaml                     # Contrato REST OpenAPI 3.1.0 y métricas
│   └── iac-and-netbox-contracts.md      # Contratos NetBox v4.1 REST y playbooks Ansible
└── checklists/
    └── requirements.md                  # Checklist de calidad de spec.md
```

### Source Code (repository root)

```text
netpulse-provisioner/
├── .github/
│   └── workflows/
│       └── ci.yml                       # Pipeline CI: ruff, ansible-lint, pytest (mocks), docker compose build
├── backend/
│   ├── Dockerfile                       # Imagen Python 3.12-slim no-root con FastAPI + ansible-runner + openssh-client
│   ├── pyproject.toml                   # Dependencias, configuración de ruff y pytest
│   ├── alembic.ini                      # Configuración de migraciones Alembic
│   ├── alembic/
│   │   ├── env.py
│   │   └── versions/                    # Migración inicial del esquema data-model.md
│   └── app/
│       ├── __init__.py
│       ├── main.py                      # Inicialización FastAPI, middleware request_id, seed seguro, archivos estáticos frontend
│       ├── core/
│       │   ├── config.py                # Pydantic BaseSettings cargado desde entorno (.env)
│       │   ├── security.py              # PyJWT (encode/decode), hashing de contraseñas y dependencias RBAC
│       │   ├── logging.py               # Logger JSON estructurado con ContextVar request_id
│       │   └── metrics.py               # Métricas prometheus-client (latencia, conteo por estado/rol, fallos IaC)
│       ├── db/
│       │   ├── base.py                  # Base declarativa SQLAlchemy 2.0
│       │   └── session.py               # Engine asíncrono asyncpg y AsyncSessionLocal
│       ├── models/
│       │   ├── user.py
│       │   ├── provisioning_request.py
│       │   ├── state_transition_audit.py
│       │   ├── execution_log.py
│       │   └── network_allocation.py
│       ├── schemas/
│       │   ├── auth.py
│       │   ├── request.py
│       │   └── audit.py
│       ├── services/
│       │   ├── netbox_client.py         # Cliente httpx.AsyncClient hacia NetBox v4.1 (VLANGroup, available-vlans/prefixes, DELETE)
│       │   ├── ansible_service.py       # Wrapper ansible-runner con timeout estricto y captura stdout/stderr
│       │   └── provisioner.py           # Máquina de estados, advisory lock, orquestación y rollback compensatorio
│       └── api/
│           ├── deps.py                  # Inyección de sesión DB, usuario autenticado y verificación RBAC
│           └── routes/
│               ├── auth.py              # POST /api/v1/auth/login
│               ├── requests.py          # POST/GET /api/v1/requests, GET /{id}, POST /{id}/approve, POST /{id}/deprovision
│               ├── audit.py             # GET /api/v1/audit (solo sre_admin)
│               └── observability.py     # GET /api/v1/health y GET /metrics
├── ansible/
│   ├── ansible.cfg                      # Configuración determinista de Ansible
│   ├── inventory/
│   │   └── hosts.yml                    # Inventario apuntando a target-edge-node (usuario netops)
│   ├── playbooks/
│   │   ├── provision_vlan.yml           # Creación idempotente de eth0.<vlan_id>, gateway IP y reglas iptables
│   │   └── deprovision_vlan.yml         # Limpieza idempotente de reglas iptables y subinterfaz eth0.<vlan_id>
│   └── .ssh/                            # Llaves SSH generadas localmente (directorio ignorado por Git, montado :ro)
├── target-node/
│   ├── Dockerfile                       # Ubuntu 24.04 minimal con openssh-server, iproute2, iptables, sudo, python3
│   ├── entrypoint.sh                    # Prepara permisos de authorized_keys e inicia sshd en primer plano
│   └── sudoers-netops                   # Regla sudoers restringida exclusivamente a /usr/sbin/ip y /usr/sbin/iptables
├── frontend/
│   ├── index.html                       # Portal web zero-build (HTML5 + Tailwind CSS CDN)
│   └── app.js                           # Login JWT por rol, formulario, polling adaptativo y modal de logs Ansible
├── scripts/
│   ├── bootstrap_netbox.sh              # #!/usr/bin/env bash + set -euo pipefail (crea VLANGroup 100-999 y 10.50.0.0/16)
│   ├── healthcheck.sh                   # #!/usr/bin/env bash + set -euo pipefail (verifica pila, /health, /metrics, SSH)
│   └── backup_audit.sh                  # #!/usr/bin/env bash + set -euo pipefail (pg_dump comprimido con retención/rotación)
├── tests/
│   ├── conftest.py                      # Fixtures async DB, tokens JWT developer/sre_admin, mocks NetBox/Ansible
│   ├── unit/
│   │   ├── test_security_rbac.py        # JWT, expiración y permisos developer vs sre_admin
│   │   ├── test_state_machine.py        # Matriz de transiciones y rechazo de transiciones inválidas
│   │   └── test_netbox_client.py        # Mocks con respx para available-vlans, available-prefixes y rollback
│   ├── integration/
│   │   ├── test_provisioning_flow.py    # Flujo end-to-end PENDING -> COMPLETED, rollback ante fallo y deprovision
│   │   └── test_observability.py        # Validación de logs JSON con request_id y métricas GET /metrics
│   └── contract/
│       └── test_openapi_and_scripts.py  # Verificación de rutas OpenAPI y presencia de set -euo pipefail en /scripts
├── docker-compose.yml                   # Orquestación ligera de los 6 servicios con límites de RAM
├── .env.example                         # Documentación de todas las variables requeridas sin secretos reales
└── .gitignore                           # Excluye .env, ansible/.ssh/*, backups/, __pycache__/, .venv/
```

**Structure Decision**: Se adopta una estructura modular multi-componente (`backend/`, `ansible/`, `target-node/`, `frontend/`, `scripts/`, `tests/`) con un único repositorio y un portal *zero-build* servido directamente por FastAPI, evitando contenedores web adicionales y maximizando la cohesión y eficiencia de RAM local.

## Container Topology & Resource Budget

La pila `docker-compose.yml` opera sobre una red bridge dedicada (`netpulse-net`) con los siguientes 6 servicios acotados en memoria (objetivo total local ~1.2–1.6 GB):

| Servicio | Imagen / Build | Puertos Expuestos | Privilegios / Seguridad | Límite RAM (`mem_limit`) | Rol y Persistencia |
|----------|----------------|-------------------|-------------------------|--------------------------|--------------------|
| `app-db` | `postgres:16-alpine` | Interno `5432` | Usuario dedicado no-root en DB, credenciales vía `.env` | `256m` | Persiste `users`, `provisioning_requests`, `state_transition_audits`, `execution_logs` y `network_allocations` (volumen `app_db_data`). |
| `netbox-db` | `postgres:16-alpine` | Interno `5432` | Credenciales dedicadas vía `.env` | `256m` | Base de datos exclusiva de NetBox (volumen `netbox_db_data`). |
| `netbox-redis` | `redis:7-alpine` | Interno `6379` | Sin exposición al host; `maxmemory 64mb` | `96m` | Caché ligera requerida por NetBox v4.1. |
| `netbox` | `netboxcommunity/netbox:v4.1-3.0.2` | `8080:8080` (opcional local) | `WORKERS=1`, `GRANIAN_WORKERS=1`, `HOUSEKEEPING_INTERVAL=0`, sin `netbox-worker` RQ separado | `640m` | Fuente de verdad IPAM/VLAN (`100–999` y `10.50.0.0/16`) con `SUPERUSER_API_TOKEN` desde `.env`. |
| `backend` | `./backend/Dockerfile` | `8000:8000` | Usuario no-root en contenedor; llave SSH montada `:ro`; variables desde `.env` | `256m` | API FastAPI + Portal Web estático + `ansible-runner` + `/metrics`. |
| `target-edge-node` | `./target-node/Dockerfile` | Interno `22` | `cap_add: ["NET_ADMIN"]` (sin `privileged: true`); `netops` no-root + `sudoers` acotado a `ip`/`iptables`; llave pública `:ro` | `128m` | Nodo Linux donde Ansible crea/elimina subinterfaces `eth0.<vlan_id>` y reglas `iptables`. |

**Presupuesto agregado máximo (`mem_limit` sumado)**: `1632 MB` (~1.6 GB techo máximo; consumo típico en reposo ~950 MB–1.2 GB).

## Architecture, State Machine & Rollback Flow

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Developer / SRE Admin
    participant API as FastAPI Backend
    participant DB as PostgreSQL (app-db)
    participant NB as NetBox v4.1 REST
    participant Ans as ansible-runner
    participant Edge as target-edge-node

    Dev->>API: POST /api/v1/requests (JWT)
    API->>DB: INSERT provisioning_requests (PENDING) + audit
    API-->>Dev: 202 Accepted (request_id, X-Request-ID)

    Note over API,NB: Background Task (VALIDATING) + pg_advisory_lock
    API->>DB: Transición PENDING -> VALIDATING + validar cuota
    API->>NB: POST available-vlans (100-999) + POST available-prefixes (/24|/26)
    alt Fallo de cuota, capacidad o NetBox
        NB-->>API: Error / Sin capacidad
        API->>NB: Rollback VLAN si ya fue creada (DELETE)
        API->>DB: Transición VALIDATING -> FAILED + causa
    else VLAN y Prefijo confirmados
        NB-->>API: vlan_id + ip_prefix
        API->>DB: Guardar network_allocations + Transición -> PROVISIONING
        API->>Ans: Ejecutar provision_vlan.yml (timeout 120s)
        Ans->>Edge: SSH netops (eth0.<vlan_id>, gateway, iptables)
        alt Ansible rc == 0
            Edge-->>Ans: Convergencia OK
            API->>DB: Guardar execution_logs + Transición -> COMPLETED
        else Ansible rc != 0 o timeout
            Edge-->>Ans: Error / Timeout
            API->>NB: Rollback compensatorio (DELETE prefix -> DELETE vlan)
            API->>DB: Guardar logs + Transición -> FAILED (ROLLED_BACK | ROLLBACK_FAILED)
        end
    end
```

## Complexity Tracking

> Sin violaciones constitucionales detectadas; no se requieren excepciones.
