# Data Model: NetPulse-Provisioner

**Feature**: `001-vlan-self-service-portal`  
**Database Engine**: PostgreSQL 16 (`app-db`, `postgres:16-alpine`)  
**ORM & Migrations**: SQLAlchemy 2.0 (async con `asyncpg`) + Alembic  
**Timestamps**: Todos los campos temporales se almacenan en `TIMESTAMP WITH TIME ZONE` (`TIMESTAMPTZ`) en UTC.

---

## Diagrama Entidad-Relación

```mermaid
erDiagram
    users ||--o{ provisioning_requests : "submits"
    users ||--o{ state_transition_audits : "triggers"
    provisioning_requests ||--o{ state_transition_audits : "audits"
    provisioning_requests ||--o{ execution_logs : "records"
    provisioning_requests ||--o| network_allocations : "allocates"

    users {
        uuid id PK
        varchar username UK
        varchar password_hash
        varchar role
        integer max_active_vlans
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    provisioning_requests {
        uuid request_id PK
        uuid requester_id FK
        varchar tenant
        varchar environment
        text description
        smallint subnet_size
        varchar status
        integer vlan_id
        varchar ip_prefix
        varchar gateway_ip
        varchar rollback_status
        text error_message
        boolean requires_approval
        uuid approved_by FK
        timestamptz approved_at
        timestamptz created_at
        timestamptz updated_at
    }

    state_transition_audits {
        bigserial id PK
        uuid request_id FK
        varchar from_state
        varchar to_state
        uuid actor_user_id FK
        varchar actor_username
        varchar actor_role
        integer vlan_id
        varchar ip_prefix
        text reason
        timestamptz occurred_at
    }

    execution_logs {
        bigserial id PK
        uuid request_id FK
        varchar operation_type
        varchar playbook_name
        varchar runner_status
        integer return_code
        text stdout
        text stderr
        timestamptz started_at
        timestamptz finished_at
        numeric duration_seconds
    }

    network_allocations {
        uuid id PK
        uuid request_id FK
        integer netbox_vlan_object_id
        integer netbox_prefix_object_id
        integer vlan_id
        varchar ip_prefix
        varchar gateway_ip
        varchar edge_interface_name
        varchar allocation_status
        timestamptz allocated_at
        timestamptz released_at
    }
```

---

## Definición Detallada de Tablas

### 1. `users`

Almacena identidades locales autenticadas mediante JWT y sus cuotas de aprovisionamiento.

| Columna | Tipo PostgreSQL | Restricciones | Descripción |
|---------|----------------|---------------|-------------|
| `id` | `UUID` | `PRIMARY KEY`, default `gen_random_uuid()` | Identificador interno del usuario |
| `username` | `VARCHAR(64)` | `NOT NULL`, `UNIQUE` | Nombre de usuario para login |
| `password_hash` | `VARCHAR(255)` | `NOT NULL` | Hash seguro de contraseña (Argon2/bcrypt); nunca texto plano |
| `role` | `VARCHAR(20)` | `NOT NULL`, `CHECK (role IN ('developer', 'sre_admin'))` | Rol RBAC inmutable por petición |
| `max_active_vlans` | `INTEGER` | `NOT NULL`, default `5`, `CHECK (max_active_vlans >= 0)` | Cuota máxima de segmentos activos por usuario |
| `is_active` | `BOOLEAN` | `NOT NULL`, default `TRUE` | Permite deshabilitar cuentas sin perder integridad histórica |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` | Marca de tiempo UTC de creación |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` | Marca de tiempo UTC de última modificación |

**Índices**:
- `ix_users_username` (`UNIQUE` sobre `username`)
- `ix_users_role` (sobre `role`)

---

### 2. `provisioning_requests`

Entidad raíz del ciclo de vida de cada solicitud de aprovisionamiento y desaprovisionamiento.

| Columna | Tipo PostgreSQL | Restricciones | Descripción |
|---------|----------------|---------------|-------------|
| `request_id` | `UUID` | `PRIMARY KEY`, default `gen_random_uuid()` | Identificador único de correlación propagado a logs, auditoría y métricas |
| `requester_id` | `UUID` | `NOT NULL`, `FOREIGN KEY -> users(id) ON DELETE RESTRICT` | Usuario que envió la solicitud |
| `tenant` | `VARCHAR(64)` | `NOT NULL`, `CHECK (length(trim(tenant)) > 0)` | Tenant lógico propietario del segmento |
| `environment` | `VARCHAR(32)` | `NOT NULL`, `CHECK (environment IN ('dev', 'staging', 'qa', 'prod'))` | Entorno destino del segmento |
| `description` | `TEXT` | `NOT NULL`, `CHECK (length(trim(description)) > 0)` | Descripción funcional de la solicitud |
| `subnet_size` | `SMALLINT` | `NOT NULL`, `CHECK (subnet_size IN (24, 26))` | Tamaño de prefijo solicitado (`/24` o `/26`) |
| `status` | `VARCHAR(20)` | `NOT NULL`, `CHECK (status IN ('PENDING', 'VALIDATING', 'PROVISIONING', 'COMPLETED', 'FAILED', 'DEPROVISIONING', 'DEPROVISIONED'))` | Estado actual en la máquina de estados |
| `vlan_id` | `INTEGER` | `NULL`, `CHECK (vlan_id IS NULL OR vlan_id BETWEEN 100 AND 999)` | VLAN ID asignado por NetBox |
| `ip_prefix` | `VARCHAR(32)` | `NULL` | Prefijo CIDR asignado por NetBox (ej. `10.50.1.0/24`) |
| `gateway_ip` | `VARCHAR(32)` | `NULL` | Primera IP útil del prefijo (ej. `10.50.1.1`) |
| `rollback_status` | `VARCHAR(20)` | `NOT NULL`, default `'NOT_NEEDED'`, `CHECK (rollback_status IN ('NOT_NEEDED', 'COMPLETED', 'ROLLBACK_FAILED'))` | Estado de la compensación en NetBox ante fallos |
| `error_message` | `TEXT` | `NULL` | Causa exacta registrada cuando la solicitud transiciona a `FAILED` |
| `requires_approval` | `BOOLEAN` | `NOT NULL`, default `FALSE` | Indica si la política del entorno retuvo la solicitud en `PENDING` para aprobación `sre_admin` |
| `approved_by` | `UUID` | `NULL`, `FOREIGN KEY -> users(id) ON DELETE RESTRICT` | `sre_admin` que aprobó o forzó la ejecución cuando aplica |
| `approved_at` | `TIMESTAMPTZ` | `NULL` | Timestamp UTC de aprobación administrativa |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` | Timestamp UTC de creación (`PENDING`) |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` | Timestamp UTC de última transición |

**Índices**:
- `ix_provisioning_requests_requester_created` (`(requester_id, created_at DESC)`) — acelera vista `developer`
- `ix_provisioning_requests_status_created` (`(status, created_at DESC)`) — acelera filtros `sre_admin` y cálculo de cuotas
- `ix_provisioning_requests_tenant_status` (`(tenant, status)`) — verificación de cuotas por tenant
- `uq_active_vlan_id` (`UNIQUE (vlan_id) WHERE status IN ('VALIDATING', 'PROVISIONING', 'COMPLETED', 'DEPROVISIONING') AND vlan_id IS NOT NULL`) — índice parcial que garantiza a nivel de motor que dos recursos activos jamás compartan el mismo `vlan_id`
- `uq_active_ip_prefix` (`UNIQUE (ip_prefix) WHERE status IN ('VALIDATING', 'PROVISIONING', 'COMPLETED', 'DEPROVISIONING') AND ip_prefix IS NOT NULL`) — índice parcial que impide colisión de prefijo activo

---

### 3. `state_transition_audits`

Bitácora inmutable (solo inserciones, *append-only*) de toda transición de estado para auditoría post-mortem y cumplimiento del Principio II.

| Columna | Tipo PostgreSQL | Restricciones | Descripción |
|---------|----------------|---------------|-------------|
| `id` | `BIGSERIAL` | `PRIMARY KEY` | Secuencia monotónica de ordenamiento |
| `request_id` | `UUID` | `NOT NULL`, `FOREIGN KEY -> provisioning_requests(request_id) ON DELETE RESTRICT` | Solicitud auditada |
| `from_state` | `VARCHAR(20)` | `NULL` | Estado origen (`NULL` en la creación inicial hacia `PENDING`) |
| `to_state` | `VARCHAR(20)` | `NOT NULL` | Estado destino |
| `actor_user_id` | `UUID` | `NULL`, `FOREIGN KEY -> users(id) ON DELETE RESTRICT` | Usuario responsable (`NULL` cuando es transición automática del orquestador) |
| `actor_username` | `VARCHAR(64)` | `NOT NULL` | Snapshot del nombre de usuario o `'system'` |
| `actor_role` | `VARCHAR(20)` | `NOT NULL` | Snapshot del rol (`developer`, `sre_admin`, `system`) |
| `vlan_id` | `INTEGER` | `NULL` | Snapshot de `vlan_id` en el momento de la transición |
| `ip_prefix` | `VARCHAR(32)` | `NULL` | Snapshot de `ip_prefix` en el momento de la transición |
| `reason` | `TEXT` | `NULL` | Motivo de la transición, detalle de error o acción administrativa |
| `occurred_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` | Timestamp UTC exacto de la transición |

**Índices**:
- `ix_state_transition_audits_request_occurred` (`(request_id, occurred_at ASC, id ASC)`)
- `ix_state_transition_audits_occurred` (`(occurred_at DESC)`) — consultas globales de auditoría `sre_admin`

---

### 4. `execution_logs`

Almacena cada ejecución de `ansible-runner` (`provision_vlan.yml` o `deprovision_vlan.yml`) con su salida completa y métricas de duración.

| Columna | Tipo PostgreSQL | Restricciones | Descripción |
|---------|----------------|---------------|-------------|
| `id` | `BIGSERIAL` | `PRIMARY KEY` | Identificador secuencial del registro |
| `request_id` | `UUID` | `NOT NULL`, `FOREIGN KEY -> provisioning_requests(request_id) ON DELETE RESTRICT` | Solicitud asociada |
| `operation_type` | `VARCHAR(20)` | `NOT NULL`, `CHECK (operation_type IN ('provision', 'deprovision'))` | Tipo de operación IaC |
| `playbook_name` | `VARCHAR(128)` | `NOT NULL`, `CHECK (playbook_name IN ('provision_vlan.yml', 'deprovision_vlan.yml'))` | Playbook ejecutado |
| `runner_status` | `VARCHAR(32)` | `NOT NULL` | Estado reportado por `ansible-runner` (`successful`, `failed`, `timeout`, `canceled`) |
| `return_code` | `INTEGER` | `NULL` | Código de retorno (`0` éxito, `!= 0` error, `NULL` si timeout forzado) |
| `stdout` | `TEXT` | `NOT NULL`, default `''` | Salida estándar completa capturada |
| `stderr` | `TEXT` | `NOT NULL`, default `''` | Salida de error completa capturada |
| `started_at` | `TIMESTAMPTZ` | `NOT NULL` | Timestamp UTC de inicio de ejecución |
| `finished_at` | `TIMESTAMPTZ` | `NULL` | Timestamp UTC de finalización (`NULL` mientras está en curso) |
| `duration_seconds` | `NUMERIC(10,3)` | `NULL` | Duración total en segundos para correlación con métricas Prometheus |

**Índices**:
- `ix_execution_logs_request_started` (`(request_id, started_at DESC)`)
- `ix_execution_logs_playbook_rc` (`(playbook_name, return_code)`)

---

### 5. `network_allocations`

Mantiene el vínculo exacto entre la solicitud en `app-db`, los objetos creados en NetBox (`netbox_vlan_object_id`, `netbox_prefix_object_id`) y la subinterfaz materializada en `target-edge-node` (`eth0.<vlan_id>`). Permite ejecutar rollback compensatorio y desaprovisionamiento precisos mediante los IDs exactos de NetBox.

| Columna | Tipo PostgreSQL | Restricciones | Descripción |
|---------|----------------|---------------|-------------|
| `id` | `UUID` | `PRIMARY KEY`, default `gen_random_uuid()` | Identificador de la asignación |
| `request_id` | `UUID` | `NOT NULL`, `UNIQUE`, `FOREIGN KEY -> provisioning_requests(request_id) ON DELETE RESTRICT` | Relación 1:1 con la solicitud |
| `netbox_vlan_object_id` | `INTEGER` | `NULL` | ID numérico interno del objeto VLAN en NetBox (para `DELETE /api/ipam/vlans/{id}/`) |
| `netbox_prefix_object_id` | `INTEGER` | `NULL` | ID numérico interno del objeto Prefix en NetBox (para `DELETE /api/ipam/prefixes/{id}/`) |
| `vlan_id` | `INTEGER` | `NOT NULL`, `CHECK (vlan_id BETWEEN 100 AND 999)` | VLAN ID asignado |
| `ip_prefix` | `VARCHAR(32)` | `NULL` | Prefijo CIDR asignado (puede ser `NULL` brevemente si falla la reserva del prefijo tras crear la VLAN) |
| `gateway_ip` | `VARCHAR(32)` | `NULL` | Primera IP útil del prefijo |
| `edge_interface_name` | `VARCHAR(32)` | `NOT NULL` | Nombre determinista `eth0.<vlan_id>` |
| `allocation_status` | `VARCHAR(24)` | `NOT NULL`, `CHECK (allocation_status IN ('RESERVED', 'ACTIVE', 'ROLLED_BACK', 'RELEASED', 'ROLLBACK_FAILED'))` | Ciclo de vida del recurso en NetBox y edge |
| `allocated_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` | Timestamp UTC de reserva en NetBox |
| `released_at` | `TIMESTAMPTZ` | `NULL` | Timestamp UTC de liberación o rollback |

**Índices**:
- `ix_network_allocations_status` (`(allocation_status)`)
- `ix_network_allocations_vlan_id` (`(vlan_id)`)

---

## Matriz de Transiciones de la Máquina de Estados

El servicio de dominio (`app/services/provisioner.py`) DEBE validar estrictamente esta tabla antes de cualquier actualización de `provisioning_requests.status`:

| Estado Origen | Estados Destino Permitidos | Actor Autorizado | Condición / Efecto |
|---------------|----------------------------|------------------|--------------------|
| `NULL` | `PENDING` | `developer`, `sre_admin` | Creación inicial de solicitud validada |
| `PENDING` | `VALIDATING` | `system` (auto) o `sre_admin` (aprobación manual si `requires_approval=true`) | Inicia verificación de cuota y reserva en NetBox |
| `PENDING` | `FAILED` | `sre_admin` o `system` | Rechazo administrativo o cancelación temprana |
| `VALIDATING` | `PROVISIONING` | `system` | Cuota válida + VLAN y prefijo reservados en NetBox + `network_allocations` persistida |
| `VALIDATING` | `FAILED` | `system` | Cuota excedida, capacidad agotada o error NetBox; ejecuta rollback si la VLAN ya se había creado |
| `PROVISIONING` | `COMPLETED` | `system` | `provision_vlan.yml` finaliza con `rc == 0`; `allocation_status -> ACTIVE` |
| `PROVISIONING` | `FAILED` | `system` | `provision_vlan.yml` falla (`rc != 0`) o timeout; dispara rollback compensatorio automático en NetBox (`ROLLED_BACK` o `ROLLBACK_FAILED`) |
| `COMPLETED` | `DEPROVISIONING` | `sre_admin` | Inicio exclusivo de desaprovisionamiento controlado |
| `DEPROVISIONING` | `DEPROVISIONED` | `system` | `deprovision_vlan.yml` retorna `rc == 0` y NetBox libera prefijo y VLAN (`allocation_status -> RELEASED`) |
| `DEPROVISIONING` | `FAILED` | `system` | Fallo en `deprovision_vlan.yml` o al liberar en NetBox; recursos permanecen marcados para reintento seguro |
| `FAILED` | `DEPROVISIONING` | `sre_admin` | Permitido **únicamente** si la transición previa hacia `FAILED` provino de `DEPROVISIONING` (reintento idempotente de baja) |

Cualquier transición fuera de esta matriz DEBE lanzar una excepción de dominio (`InvalidStateTransitionError`) y responder HTTP `409 Conflict` sin alterar la base de datos.

---

## Reglas de Validación y Concurrencia

1. **Cuota Activa**: Un recurso consume cuota cuando su `status` está en `('PENDING', 'VALIDATING', 'PROVISIONING', 'COMPLETED', 'DEPROVISIONING')`.
2. **Exclusión Mutua en `VALIDATING`**: Antes de consultar cuota y reservar en NetBox, el orquestador adquiere un `pg_advisory_lock(hashtext('netpulse_ipam_allocation'))` para evitar race conditions multi-petición.
3. **Cálculo Determinista de Gateway**: Usando `ipaddress.ip_network(ip_prefix, strict=True)`, `gateway_ip = str(next(network.hosts()))` (para `/24` y `/26`, siempre la primera dirección host útil `.1`, `.65`, `.129` o `.193`).
4. **Inmutabilidad de Auditoría**: Ningún endpoint ni servicio ejecuta `DELETE` o `UPDATE` sobre `state_transition_audits` ni sobre `execution_logs` finalizados.
