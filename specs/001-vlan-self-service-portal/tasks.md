---
description: "Desglose ejecutable y verificable de tareas para NetPulse-Provisioner (5 Hitos Incrementales)"
---

# Tasks: NetPulse-Provisioner — Portal de Aprovisionamiento Self-Service & IaC

**Input**: Documentos de diseño en `specs/001-vlan-self-service-portal/` (`plan.md`, `spec.md`, `research.md`, `data-model.md`, `contracts/openapi.yaml`, `contracts/iac-and-netbox-contracts.md`, `quickstart.md`) y Constitución v1.0.0 (`.specify/memory/constitution.md`).

**Prerequisites**: `plan.md` (requerido), `spec.md` (5 historias de usuario `US1`–`US5`), `research.md`, `data-model.md`, `contracts/` y `quickstart.md`.

**Tests**: Incluidas explícitamente en el Hito 3 y Hito 5 conforme al Principio V de la Constitución v1.0.0 (`pytest` + `pytest-asyncio` con mocks de NetBox y `ansible-runner`).

**Organization**: Las tareas están estructuradas estrictamente en **5 Hitos Incrementales (Milestones)** solicitados para implementación y validación secuencial, manteniendo trazabilidad directa a las fases de Spec Kit y a cada historia de usuario (`[US1]` a `[US5]`).

## Format: `[ID] [P?] [Story?] Description`

- **[P]**: Tarea paralelizable (opera sobre archivos distintos sin dependencias incompletas dentro de su bloque)
- **[Story]**: Historia de usuario asociada (`[US1]`, `[US2]`, `[US3]`, `[US4]`, `[US5]`); se omite en tareas de Setup, Foundational, arnés compartido de pruebas y CI/Documentación transversal
- Todas las tareas incluyen rutas de archivo exactas relativas a la raíz `netpulse-provisioner/`

## Path Conventions

- **Backend FastAPI + Alembic**: `backend/app/`, `backend/alembic/`, `backend/pyproject.toml`, `backend/Dockerfile`
- **Automatización Ansible & SSH**: `ansible/ansible.cfg`, `ansible/inventory/`, `ansible/playbooks/`, `ansible/ssh/`
- **Nodo Destino**: `target-node/`
- **Portal Web Zero-Build**: `frontend/`
- **Scripts Operativos Bash**: `scripts/`
- **Suite de Pruebas**: `tests/unit/`, `tests/integration/`, `tests/contract/`
- **CI & Orquestación**: `.github/workflows/ci.yml`, `docker-compose.yml`, `.env.example`, `.gitignore`, `README.md`

---

## Hito 1 — Infraestructura Base, Docker Compose Ligero y Scripts Operativos *(Phase 1: Setup & Shared Infrastructure)*

**Purpose**: Inicializar el esqueleto del repositorio, aislamiento de secretos/llaves SSH, contenedor de red `target-edge-node` bajo mínimo privilegio, topología ligera de 6 servicios en `docker-compose.yml` y los 3 scripts operativos en Bash defensivo (`set -euo pipefail`).

- [X] T001 Crear estructura de directorios del proyecto y marcadores iniciales (incluyendo soporte de montaje de llaves SSH sin secretos versionados) en `backend/app/__init__.py`, `ansible/ssh/.gitkeep`, `frontend/.gitkeep` y `tests/__init__.py`
- [X] T002 [P] Configurar reglas de exclusión de secretos, llaves SSH locales (`ansible/ssh/id_*`, `ansible/ssh/*.pub`, `ansible/.ssh/`), respaldos y cachés en `.gitignore`
- [X] T003 [P] Documentar todas las variables de entorno requeridas con valores de ejemplo no sensibles (`POSTGRES_*`, `DATABASE_URL`, `JWT_SECRET_KEY`, `JWT_EXPIRE_MINUTES`, `SEED_DEVELOPER_*`, `SEED_ADMIN_*`, `NETBOX_URL`, `NETBOX_TOKEN`, `SUPERUSER_API_TOKEN`, `NETBOX_VLAN_GROUP_SLUG`, `NETBOX_PARENT_PREFIX`, `ANSIBLE_SSH_KEY_PATH=/app/ansible/ssh/id_ed25519`, `ANSIBLE_TIMEOUT_SECONDS`) en `.env.example`
- [X] T004 [P] Implementar política `sudoers` de mínimo privilegio restringida exclusivamente a `/usr/sbin/ip` y `/usr/sbin/iptables` para el usuario `netops` en `target-node/sudoers-netops` y script de arranque `sshd` seguro (`PasswordAuthentication no`, `PermitRootLogin no`) en `target-node/entrypoint.sh`
- [X] T005 Construir imagen ligera Ubuntu 24.04 con `openssh-server`, `iproute2`, `iptables`, `sudo`, `python3` y cuenta no-root `netops` en `target-node/Dockerfile`
- [X] T006 [P] Definir manifiesto Python (`fastapi`, `uvicorn`, `sqlalchemy[asyncio]`, `asyncpg`, `alembic`, `pydantic-settings`, `PyJWT`, `pwdlib[bcrypt]`, `httpx`, `ansible-runner`, `prometheus-client` y dependencias dev `ruff`, `pytest`, `pytest-asyncio`, `respx`) en `backend/pyproject.toml` e imagen no-root con `openssh-client` en `backend/Dockerfile`
- [X] T007 Definir topología ligera de los 6 servicios (`app-db`, `netbox-db`, `netbox-redis`, `netbox` `netboxcommunity/netbox:v4.1-3.0.2` con `WORKERS=1`, `GRANIAN_WORKERS=1`, `HOUSEKEEPING_INTERVAL=0` sin `netbox-worker` separado, `backend` y `target-edge-node` con `cap_add: ["NET_ADMIN"]`, volúmenes `:ro` para `ansible/ssh` y techos `mem_limit`) en `docker-compose.yml`
- [X] T008 [P] Implementar script Bash defensivo (`#!/usr/bin/env bash` y `set -euo pipefail`) para aprovisionar idempotentemente en NetBox v4.1 el VLAN Group (`vid_ranges: [[100, 999]]`) y el prefijo contenedor `10.50.0.0/16` en `scripts/bootstrap_netbox.sh`
- [X] T009 [P] Implementar script Bash defensivo (`#!/usr/bin/env bash` y `set -euo pipefail`) para verificar salud de contenedores, `/api/v1/health`, `/metrics`, API de NetBox y conectividad SSH hacia `target-edge-node` en `scripts/healthcheck.sh`
- [X] T010 [P] Implementar script Bash defensivo (`#!/usr/bin/env bash` y `set -euo pipefail`) para respaldo comprimido `pg_dump` de `app-db` con política de retención/rotación configurable en `scripts/backup_audit.sh`

**Checkpoint Hito 1**: `docker compose config` valida sin errores, `target-edge-node` construye con usuario `netops` y `cap_add: ["NET_ADMIN"]` (sin `privileged: true`), y los 3 scripts en `scripts/` pasan `bash -n` e incluyen `set -euo pipefail`.

---

## Hito 2 — Backend Core, Persistencia PostgreSQL + Alembic, RBAC JWT e Integración NetBox API

**Purpose**: Levantar el núcleo asíncrono FastAPI, esquema relacional completo en PostgreSQL 16 (`app-db`) con Alembic, seguridad Zero-Trust JWT + RBAC (`developer` y `sre_admin`), correlación `request_id` en logs JSON, cliente `httpx` para NetBox v4.1 con rollback compensatorio y endpoints REST principales.

### Subfase 2A — Foundational Core *(Phase 2: Blocking Prerequisites)*

**⚠️ CRITICAL**: Estas tareas bloquean la implementación de todas las historias de usuario.

- [X] T011 Implementar configuración centralizada y validación de variables de entorno mediante `pydantic-settings` en `backend/app/core/config.py`
- [X] T012 [P] Implementar formateador de logs JSON estructurado e inyección/propagación asíncrona de `request_id` vía `contextvars.ContextVar` en `backend/app/core/logging.py`
- [X] T013 Configurar `DeclarativeBase` SQLAlchemy 2.0, motor asíncrono `asyncpg` y proveedor de sesión `get_db` (`AsyncSessionLocal`) en `backend/app/db/base.py` y `backend/app/db/session.py`
- [X] T014 Configurar entorno de migraciones asíncronas de base de datos en `backend/alembic.ini` y `backend/alembic/env.py`
- [X] T015 Implementar endpoint público `GET /api/v1/health` comprobando conectividad hacia `app-db` y NetBox conforme a `specs/001-vlan-self-service-portal/contracts/openapi.yaml` en `backend/app/api/routes/observability.py`
- [X] T016 Inicializar aplicación FastAPI con middleware `X-Request-ID`, manejadores uniformes `ErrorResponse` (con `request_id`) y ciclo de vida `lifespan` en `backend/app/main.py`

### Subfase 2B — User Story 2: Control de Acceso RBAC y Auditoría Global para SRE Admin *(Priority: P1)*

**Goal**: Garantizar autenticación JWT obligatoria (`PyJWT`), aislamiento estricto entre `developer` y `sre_admin`, y consulta de auditoría global en UTC.

**Independent Test**: Iniciar sesión como `developer` A, `developer` B y `sre_admin`; verificar rechazo `401` sin JWT, rechazo `403` cuando un `developer` consulta `GET /api/v1/audit` o recursos ajenos, y visibilidad completa para `sre_admin`.

- [X] T017 [P] [US2] Implementar modelo ORM `User` e índices `ix_users_username` e `ix_users_role` en `backend/app/models/user.py` conforme a las definiciones canónicas en `specs/001-vlan-self-service-portal/data-model.md` para `users.id`, `users.username`, `users.password_hash`, `users.role`, `users.max_active_vlans`, `users.is_active`, `users.created_at` y `users.updated_at`
- [X] T018 [P] [US2] Implementar emisión/decodificación de JWT (`PyJWT`), hashing de contraseñas (`pwdlib`/`bcrypt`) y seed idempotente al arranque de las cuentas `developer` y `sre_admin` desde variables de entorno en `backend/app/core/security.py`
- [X] T019 [P] [US2] Definir esquemas Pydantic `LoginRequest`, `TokenResponse`, `UserProfile`, `StateTransitionAuditItem` y `AuditListResponse` según `specs/001-vlan-self-service-portal/contracts/openapi.yaml` en `backend/app/schemas/auth.py` y `backend/app/schemas/audit.py`
- [X] T020 [US2] Implementar dependencias FastAPI `get_current_user`, `require_role` y verificación de propiedad de recurso (registrando intentos denegados `401`/`403` con `request_id`) en `backend/app/api/deps.py`
- [X] T021 [US2] Implementar endpoint `POST /api/v1/auth/login` en `backend/app/api/routes/auth.py` y registrarlo en `backend/app/main.py`
- [X] T022 [US2] Implementar endpoint exclusivo `sre_admin` `GET /api/v1/audit` con filtros (`request_id`, `actor`, `from_state`, `to_state`, `from_utc`, `to_utc`, `limit`, `offset`) en `backend/app/api/routes/audit.py` y registrarlo en `backend/app/main.py`

### Subfase 2C — User Story 1 (Persistencia, Cliente NetBox v4.1 y API de Solicitudes) *(Priority: P1) 🎯 MVP Core*

**Goal**: Persistir solicitudes, auditoría de transiciones, logs y asignaciones en `app-db`, reservar VLAN (`100–999`) y prefijo (`/24` o `/26` en `10.50.0.0/16`) en NetBox v4.1 con compensación inversa, y exponer los endpoints REST de solicitudes.

**Independent Test**: Aplicar `alembic upgrade head`, autenticarse como `developer`, crear una solicitud en `POST /api/v1/requests` (`202 Accepted` con `request_id`), verificar persistencia en `PENDING -> VALIDATING`, reserva en NetBox y lectura filtrada por rol en `GET /api/v1/requests` y `GET /api/v1/requests/{request_id}`.

- [X] T023 [P] [US1] Implementar modelo ORM `ProvisioningRequest` e índices (`ix_provisioning_requests_requester_created`, `ix_provisioning_requests_status_created`, `ix_provisioning_requests_tenant_status`, `uq_active_vlan_id`, `uq_active_ip_prefix`) en `backend/app/models/provisioning_request.py` conforme a las definiciones canónicas en `specs/001-vlan-self-service-portal/data-model.md` para `provisioning_requests.request_id`, `provisioning_requests.requester_id`, `provisioning_requests.tenant`, `provisioning_requests.environment`, `provisioning_requests.description`, `provisioning_requests.subnet_size`, `provisioning_requests.status`, `provisioning_requests.vlan_id`, `provisioning_requests.ip_prefix`, `provisioning_requests.gateway_ip`, `provisioning_requests.rollback_status`, `provisioning_requests.error_message`, `provisioning_requests.requires_approval`, `provisioning_requests.approved_by`, `provisioning_requests.approved_at`, `provisioning_requests.created_at` y `provisioning_requests.updated_at`
- [X] T024 [P] [US1] Implementar modelo ORM append-only `StateTransitionAudit` e índices (`ix_state_transition_audits_request_occurred`, `ix_state_transition_audits_occurred`) en `backend/app/models/state_transition_audit.py` conforme a las definiciones canónicas en `specs/001-vlan-self-service-portal/data-model.md` para `state_transition_audits.id`, `state_transition_audits.request_id`, `state_transition_audits.from_state`, `state_transition_audits.to_state`, `state_transition_audits.actor_user_id`, `state_transition_audits.actor_username`, `state_transition_audits.actor_role`, `state_transition_audits.vlan_id`, `state_transition_audits.ip_prefix`, `state_transition_audits.reason` y `state_transition_audits.occurred_at`
- [X] T025 [P] [US1] Implementar modelo ORM `ExecutionLog` e índices (`ix_execution_logs_request_started`, `ix_execution_logs_playbook_rc`) en `backend/app/models/execution_log.py` conforme a las definiciones canónicas en `specs/001-vlan-self-service-portal/data-model.md` para `execution_logs.id`, `execution_logs.request_id`, `execution_logs.operation_type`, `execution_logs.playbook_name`, `execution_logs.runner_status`, `execution_logs.return_code`, `execution_logs.stdout`, `execution_logs.stderr`, `execution_logs.started_at`, `execution_logs.finished_at` y `execution_logs.duration_seconds`
- [X] T026 [P] [US1] Implementar modelo ORM `NetworkAllocation` e índices (`ix_network_allocations_status`, `ix_network_allocations_vlan_id`) en `backend/app/models/network_allocation.py` y registrar todos los modelos en `backend/app/models/__init__.py` conforme a las definiciones canónicas en `specs/001-vlan-self-service-portal/data-model.md` para `network_allocations.id`, `network_allocations.request_id`, `network_allocations.netbox_vlan_object_id`, `network_allocations.netbox_prefix_object_id`, `network_allocations.vlan_id`, `network_allocations.ip_prefix`, `network_allocations.gateway_ip`, `network_allocations.edge_interface_name`, `network_allocations.allocation_status`, `network_allocations.allocated_at` y `network_allocations.released_at`
- [X] T027 [US1] Crear migración inicial de esquema con las 5 tablas, claves foráneas `ON DELETE RESTRICT`, restricciones `CHECK` e índices parciales únicos en `backend/alembic/versions/0001_initial_schema.py`
- [X] T028 [P] [US1] Implementar esquemas Pydantic `CreateProvisioningRequest`, `DeprovisionActionRequest`, `ExecutionLogItem`, `NetworkAllocationItem`, `ProvisioningRequestSummary`, `ProvisioningRequestDetail` y `ProvisioningRequestListResponse` según `specs/001-vlan-self-service-portal/contracts/openapi.yaml` en `backend/app/schemas/request.py`
- [X] T029 [P] [US1] Implementar cliente asíncrono `httpx.AsyncClient` para NetBox v4.1 (`VLANGroup` con `vid_ranges: [[100, 999]]`, `available-vlans`, `available-prefixes` y rollback compensatorio en orden `DELETE prefix -> DELETE vlan` tratando `404` como éxito idempotente) según `specs/001-vlan-self-service-portal/contracts/iac-and-netbox-contracts.md` en `backend/app/services/netbox_client.py`
- [X] T030 [US1] Implementar en `backend/app/services/provisioner.py` el guard de la matriz de estados de `data-model.md`, adquisición de `pg_advisory_lock` en `VALIDATING`, verificación de cuotas activas, cálculo determinista de `gateway_ip` (primera IP útil del prefijo) y reserva/rollback parcial en NetBox
- [X] T031 [US1] Implementar endpoints REST `POST /api/v1/requests`, `GET /api/v1/requests`, `GET /api/v1/requests/{request_id}` y `POST /api/v1/requests/{request_id}/approve` en `backend/app/api/routes/requests.py` y montarlos en `backend/app/main.py`

**Checkpoint Hito 2**: Migraciones Alembic aplicadas en `app-db`; autenticación JWT, RBAC (`developer` vs `sre_admin`), `/api/v1/health`, `/api/v1/audit`, reserva en NetBox v4.1 y persistencia de transiciones UTC verificables vía API REST.

---

## Hito 3 — Motor IaC (Ansible Playbooks + `ansible-runner`) y Desaprovisionamiento Controlado

**Purpose**: Cerrar el ciclo end-to-end sobre `target-edge-node` con playbooks estrictamente idempotentes (`provision_vlan.yml` y `deprovision_vlan.yml`), ejecución asíncrona con `ansible-runner`, rollback compensatorio automático ante fallos IaC, desaprovisionamiento exclusivo para `sre_admin` y suite completa de pruebas `pytest`.

### Subfase 3A — User Story 1 & User Story 3: Ejecución IaC Idempotente y Rollback Compensatorio *(Priority: P1 / P2)*

**Goal**: Materializar `eth0.<vlan_id>`, gateway IP y reglas `iptables` de manera idempotente en `target-edge-node`, y revertir automáticamente cualquier reserva en NetBox si Ansible falla o excede el timeout.

**Independent Test**: Aprovisionar una VLAN (`/24` y `/26`) verificando estado `COMPLETED` e interfaz activa en `target-edge-node`; reejecutar `provision_vlan.yml` comprobando `rc == 0` y 0 duplicados; simular fallo/timeout de Ansible verificando transición a `FAILED`, `rollback_status = COMPLETED` y 0 recursos huérfanos en NetBox.

- [X] T032 [P] [US1] Configurar comportamiento determinista de Ansible e inventario SSH apuntando a `target-edge-node` (`ansible_user: netops`, `sudo`, llave `/app/ansible/ssh/id_ed25519`) en `ansible/ansible.cfg` y `ansible/inventory/hosts.yml`
- [X] T033 [P] [US3] Implementar playbook estrictamente idempotente para verificar/crear subinterfaz `eth0.<vlan_id>`, levantar enlace, asignar `<gateway_ip>/<prefix_length>` sin duplicar y aplicar reglas declarativas `ansible.builtin.iptables` etiquetadas con `comment: "netpulse-vlan-{{ vlan_id }}"` en `ansible/playbooks/provision_vlan.yml`
- [X] T034 [US1] Implementar servicio asíncrono de invocación `ansible-runner` en background (`asyncio.to_thread` + `asyncio.wait_for` con `ANSIBLE_TIMEOUT_SECONDS`, captura completa de `stdout`, `stderr`, `return_code` y `duration_seconds`) en `backend/app/services/ansible_service.py`
- [X] T035 [US3] Completar en `backend/app/services/provisioner.py` la transición en segundo plano `VALIDATING -> PROVISIONING -> COMPLETED | FAILED`, guardando `execution_logs` y disparando rollback compensatorio automático en NetBox (`DELETE prefix -> DELETE vlan`, marcando `COMPLETED` o `ROLLBACK_FAILED` con log `CRITICAL`) ante `rc != 0`, excepción o timeout

### Subfase 3B — User Story 4: Desaprovisionamiento Controlado (Decommissioning) por SRE Admin *(Priority: P2)*

**Goal**: Permitir a `sre_admin` dar de baja recursos `COMPLETED`, limpiando primero `target-edge-node` de forma idempotente y liberando luego el prefijo y la VLAN en NetBox sin borrar el historial de auditoría.

**Independent Test**: Invocar `POST /api/v1/requests/{request_id}/deprovision` como `sre_admin`, verificar transición `COMPLETED -> DEPROVISIONING -> DEPROVISIONED`, ausencia de `eth0.<vlan_id>` y reglas `netpulse-vlan-<vlan_id>` en `target-edge-node`, liberación en NetBox e historial intacto en `app-db`.

- [X] T036 [P] [US4] Implementar playbook estrictamente idempotente de limpieza en orden inverso (eliminación de reglas `ansible.builtin.iptables` con `state: absent` y `comment: "netpulse-vlan-{{ vlan_id }}"` seguida de borrado condicional de `eth0.<vlan_id>`) en `ansible/playbooks/deprovision_vlan.yml`
- [X] T037 [US4] Implementar flujo asíncrono `COMPLETED -> DEPROVISIONING -> DEPROVISIONED | FAILED` (incluyendo reintento seguro cuando `FAILED` proviene de `DEPROVISIONING`, liberando NetBox únicamente tras confirmar `rc == 0` en `deprovision_vlan.yml`) en `backend/app/services/provisioner.py`
- [X] T038 [US4] Implementar endpoint exclusivo `sre_admin` `POST /api/v1/requests/{request_id}/deprovision` (retornando `202 Accepted` o `409 Conflict` ante transiciones ilegales) en `backend/app/api/routes/requests.py`

### Subfase 3C — Suite Completa de Pruebas Automatizadas `pytest`

- [X] T039 Configurar fixtures `pytest-asyncio`, base de datos de prueba aislada, cliente `httpx.AsyncClient` (`ASGITransport`), usuarios/JWT por rol (`developer` A, `developer` B, `sre_admin`) y mocks de NetBox/`ansible-runner` en `tests/conftest.py`
- [X] T040 [P] [US2] Implementar pruebas unitarias de firma/expiración JWT (`PyJWT`) y matriz de permisos RBAC (`401`/`403` entre `developer` y `sre_admin`) en `tests/unit/test_security_rbac.py`
- [X] T041 [P] [US3] Implementar pruebas unitarias de la máquina de estados (`PENDING -> VALIDATING -> PROVISIONING -> COMPLETED | FAILED`, `DEPROVISIONING -> DEPROVISIONED` y rechazo `409` de saltos ilegales) en `tests/unit/test_state_machine.py`
- [X] T042 [P] [US3] Implementar pruebas unitarias con `respx` para `netbox_client.py` (`available-vlans`, `available-prefixes`, agotamiento de pool y rollback compensatorio inverso incluyendo `404` idempotente) en `tests/unit/test_netbox_client.py`
- [X] T043 [US1] Implementar pruebas de integración end-to-end del aprovisionamiento (`/24`, `/26`), cuotas, fallo con rollback automático en NetBox y desaprovisionamiento por `sre_admin` en `tests/integration/test_provisioning_flow.py`
- [X] T044 [P] [US4] Implementar pruebas de contrato validando correspondencia de rutas/esquemas con `specs/001-vlan-self-service-portal/contracts/openapi.yaml`, estructura de playbooks y presencia de `#!/usr/bin/env bash` + `set -euo pipefail` en `scripts/*.sh` dentro de `tests/contract/test_openapi_and_scripts.py`

**Checkpoint Hito 3**: `ansible-lint ansible/playbooks/` y `pytest -v` pasan al 100%; el ciclo completo de aprovisionamiento, rollback compensatorio e idempotencia + desaprovisionamiento funciona de extremo a extremo.

---

## Hito 4 — Portal Web Self-Service (Frontend Zero-Build) *(User Story 5 — UI, Priority: P3)*

**Goal**: Entregar una experiencia web ligera *zero-build* servida por FastAPI con login por rol (`developer` y `sre_admin`), formulario validado (`/24` o `/26`), tabla con polling adaptativo en tiempo real, controles de baja/auditoría para `sre_admin` y modal de salida `ansible-runner`.

**Independent Test**: Abrir `http://localhost:8000/`, autenticarse con ambos roles, crear una solicitud desde el formulario, observar el cambio automático de estados en `<= 5 s` sin recargar la página, inspeccionar `stdout`/`stderr` y transiciones UTC en 1 clic, y ejecutar desaprovisionamiento como `sre_admin`.

- [X] T045 [P] [US5] Construir interfaz semántica HTML5 con Tailwind CSS (CDN) incluyendo pantalla/selector de login por rol (`developer` / `sre_admin`), formulario de solicitud (`/24` o `/26`), tabla de inventario y progreso, panel de auditoría global `sre_admin` y modal de logs/transiciones en `frontend/index.html`
- [X] T046 [US5] Implementar lógica cliente en Vanilla JS para sesión JWT, envío validado de solicitudes, polling adaptativo cada 3s en estados transitorios (deteniéndose y redirigiendo a login ante `401`), acciones administrativas `sre_admin` (aprobar/desaprovisionar con confirmación) y renderizado de `stdout`/`stderr` de `ansible-runner` en `frontend/app.js`
- [X] T047 [US5] Montar entrega de archivos estáticos del portal (`/` -> `frontend/index.html` y `/static` -> `frontend/`) en `backend/app/main.py` preservando las rutas `/api/v1/*` y `/metrics`

**Checkpoint Hito 4**: Portal accesible en `http://localhost:8000/`, adaptable según rol JWT, con actualización automática de estados y visualización completa de logs de ejecución.

---

## Hito 5 — Observabilidad Prometheus, CI/CD en GitHub Actions y Documentación de Portafolio *(User Story 5 — Observability + Polish & Cross-Cutting)*

**Goal**: Completar la instrumentación nativa Prometheus en `GET /metrics`, automatizar todas las compuertas constitucionales en GitHub Actions (`ruff`, `ansible-lint`, `pytest`, `docker compose build`) y publicar un `README.md` de nivel portafolio con arquitectura Mermaid y guion de demo de 60 segundos.

**Independent Test**: Verificar `GET /metrics` exponiendo histogramas y contadores tras operaciones exitosas y fallidas, ejecutar en verde `tests/integration/test_observability.py`, validar `.github/workflows/ci.yml` y recorrer `specs/001-vlan-self-service-portal/quickstart.md`.

- [X] T048 [P] [US5] Definir métricas `prometheus-client` (`netpulse_provisioning_duration_seconds`, `netpulse_requests_total` con labels `status`/`role` y `netpulse_iac_failures_total` con labels `playbook`/`reason`) en `backend/app/core/metrics.py`
- [X] T049 [US5] Exponer endpoint `GET /metrics` en `backend/app/api/routes/observability.py` e instrumentar latencia de aprovisionamiento, conteos por estado/rol y fallos IaC en `backend/app/services/provisioner.py` y `backend/app/api/routes/requests.py`
- [X] T050 [US5] Implementar pruebas de integración validando formato JSON estructurado con `request_id` (`X-Request-ID`) en logs y actualización de métricas Prometheus en `GET /metrics` dentro de `tests/integration/test_observability.py`
- [X] T051 [P] Crear pipeline de integración continua con las compuertas constitucionales (`ruff check`, `ruff format --check`, `ansible-lint`, `pytest` con mocks y `docker compose build`) en `.github/workflows/ci.yml`
- [X] T052 [P] Redactar documentación principal de nivel portafolio con diagrama de arquitectura en Mermaid.js, matriz de garantías Zero-Trust/idempotencia, instrucciones de despliegue local y guion cronometrado de grabación de 60 segundos en pantalla dividida (Portal Web + `watch ip -br addr` en `target-edge-node`) en `README.md`
- [X] T053 Ejecutar validación final de calidad y escenarios end-to-end (`ruff`, `ansible-lint`, `pytest`, `docker compose build` y scripts de `scripts/`) conforme a `specs/001-vlan-self-service-portal/quickstart.md`

**Checkpoint Hito 5**: Toda la pila, métricas Prometheus, suite de pruebas, linters, construcción Docker y documentación de portafolio superan las 5 compuertas de `.specify/memory/constitution.md` (v1.0.0).

---

## Dependencies & Execution Order

### Orden de Hitos (Milestones)

1. **Hito 1 (Setup — `T001`–`T010`)**: Sin dependencias previas; establece contenedores, red, llaves y scripts operativos.
2. **Hito 2 (`T011`–`T031`)**: Depende de Hito 1.
   - **Subfase 2A (`T011`–`T016`)** es prerrequisito bloqueante para todas las historias (`US1`–`US5`).
   - **Subfase 2B (`US2`, `T017`–`T022`)** habilita autenticación JWT y dependencias RBAC consumidas por los endpoints protegidos.
   - **Subfase 2C (`US1`, `T023`–`T031`)** habilita modelos de aprovisionamiento, migración Alembic, cliente NetBox v4.1 y API REST core.
3. **Hito 3 (`T032`–`T044`)**: Depende de Hito 2; integra playbooks Ansible, `ansible-runner`, rollback compensatorio completo (`US1`/`US3`), desaprovisionamiento (`US4`) y suite `pytest`.
4. **Hito 4 (`T045`–`T047`)**: Depende de los endpoints REST de Hito 2 e Hito 3 (`US5` UI).
5. **Hito 5 (`T048`–`T053`)**: Depende de Hito 3 y Hito 4 para instrumentar métricas finales, cerrar CI/CD y documentar la demostración completa.

### Grafo de Dependencias por Historia de Usuario

- **`US2` (P1 — RBAC, JWT y Auditoría)**: Depende de Subfase 2A (`T011`–`T016`). Independientemente verificable mediante login, control `401`/`403` y `/api/v1/audit`.
- **`US1` (P1 — Aprovisionamiento Self-Service End-to-End 🎯 MVP)**: Depende de Subfase 2A + autenticación RBAC (`T017`–`T021`). Se completa funcionalmente al cerrar `T034`/`T035`.
- **`US3` (P2 — Rollback Compensatorio e Idempotencia IaC)**: Se construye directamente sobre `netbox_client.py` (`T029`), `provision_vlan.yml` (`T033`) y `provisioner.py` (`T035`).
- **`US4` (P2 — Desaprovisionamiento Controlado SRE)**: Depende de recursos `COMPLETED` de `US1` y permisos `sre_admin` de `US2` (`T036`–`T038`).
- **`US5` (P3 — Portal Web Zero-Build y Observabilidad Operativa)**: La UI (`T045`–`T047`) consume la API de `US1`–`US4`; las métricas `GET /metrics` (`T048`–`T050`) pueden desarrollarse en paralelo con el Hito 4.

---

## Parallel Opportunities & Examples

### Ejemplo Paralelo — Hito 1 (Infraestructura y Scripts)

```text
Tras completar T001, lanzar en paralelo:
- T002: Configurar exclusiones en .gitignore
- T003: Documentar variables en .env.example
- T004: Crear target-node/sudoers-netops y target-node/entrypoint.sh
- T006: Crear backend/pyproject.toml y backend/Dockerfile
- T008: Crear scripts/bootstrap_netbox.sh
- T009: Crear scripts/healthcheck.sh
- T010: Crear scripts/backup_audit.sh
```

### Ejemplo Paralelo — Hito 2 (Modelos ORM y Cliente NetBox en `[US1]`)

```text
Tras completar Subfase 2A (T011-T016), lanzar en paralelo los modelos y cliente HTTP:
- T023: Modelo ProvisioningRequest en backend/app/models/provisioning_request.py
- T024: Modelo StateTransitionAudit en backend/app/models/state_transition_audit.py
- T025: Modelo ExecutionLog en backend/app/models/execution_log.py
- T026: Modelo NetworkAllocation en backend/app/models/network_allocation.py
- T028: Esquemas Pydantic en backend/app/schemas/request.py
- T029: Cliente asíncrono NetBox v4.1 en backend/app/services/netbox_client.py
```

### Ejemplo Paralelo — Hito 3 (Playbooks Ansible y Pruebas Unitarias)

```text
En paralelo durante el Hito 3:
- T032: Configuración e inventario en ansible/ansible.cfg y ansible/inventory/hosts.yml
- T033: Playbook idempotente en ansible/playbooks/provision_vlan.yml
- T036: Playbook idempotente en ansible/playbooks/deprovision_vlan.yml

Y tras T039 (tests/conftest.py), ejecutar en paralelo:
- T040: tests/unit/test_security_rbac.py
- T041: tests/unit/test_state_machine.py
- T042: tests/unit/test_netbox_client.py
- T044: tests/contract/test_openapi_and_scripts.py
```

---

## Implementation Strategy

### Alcance MVP Recomendado

1. Completar **Hito 1** (`T001`–`T010`): Pila contenerizada ligera + scripts defensivos operativos.
2. Completar **Hito 2** (`T011`–`T031`): Base de datos auditada, JWT/RBAC (`US2`) y reserva en NetBox (`US1`).
3. Completar **Subfase 3A** (`T032`–`T035`): Aprovisionamiento real idempotente en `target-edge-node` + rollback compensatorio (`US1` + `US3`).
4. **STOP & VALIDATE MVP**: Verificar aprovisionamiento `/24` y `/26` vía API con subinterfaz `eth0.<vlan_id>` activa en `target-edge-node`.

### Entrega Incremental por Hito

- **Incremento 1 (Hito 1)**: Infraestructura reproducible en local (<1.6 GB techo RAM) y scripts `bootstrap`/`healthcheck`/`backup`.
- **Incremento 2 (Hito 2)**: API segura Zero-Trust conectada a PostgreSQL 16 y NetBox v4.1.
- **Incremento 3 (Hito 3)**: Automatización Ansible completa (alta, rollback y baja controlada) respaldada por `pytest`.
- **Incremento 4 (Hito 4)**: Portal web self-service *zero-build* con seguimiento en tiempo real.
- **Incremento 5 (Hito 5)**: Observabilidad Prometheus, pipeline GitHub Actions CI y `README.md` con guion de demostración de 60s.
