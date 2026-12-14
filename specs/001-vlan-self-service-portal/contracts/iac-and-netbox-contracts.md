# Contratos de Integración: NetBox v4.1 REST & Ansible IaC (`ansible-runner`)

**Feature**: `001-vlan-self-service-portal`  
**Date**: 2026-12-05

Este documento especifica los contratos exactos de comunicación externa entre el backend FastAPI, la API REST de NetBox v4.1 y los playbooks idempotentes ejecutados mediante `ansible-runner` contra `target-edge-node`.

---

## 1. Contrato NetBox v4.1 REST API (`app/services/netbox_client.py`)

### Cabeceras Comunes

- `Authorization: Token <NETBOX_TOKEN>` (cargado desde variable de entorno)
- `Content-Type: application/json`
- `Accept: application/json`
- `X-Request-ID: <request_id>` (propagado para trazabilidad)

### 1.1 Bootstrap Inicial (`/scripts/bootstrap_netbox.sh`)

1. **Crear/verificar VLAN Group (`netpulse-vlans`)**:
   - Consulta previa: `GET /api/ipam/vlan-groups/?slug=netpulse-vlans`
   - Si `count == 0`, crear con:
     - `POST /api/ipam/vlan-groups/`
     - Payload (esquema NetBox v4.1 usando `vid_ranges`, no `min_vid`/`max_vid`):
       ```json
       {
         "name": "NetPulse Edge VLANs",
         "slug": "netpulse-vlans",
         "vid_ranges": [[100, 999]],
         "description": "Rango gestionado por NetPulse-Provisioner"
       }
       ```
2. **Crear/verificar Prefijo Padre (`10.50.0.0/16`)**:
   - Consulta previa: `GET /api/ipam/prefixes/?prefix=10.50.0.0/16`
   - Si `count == 0`, crear con:
     - `POST /api/ipam/prefixes/`
     - Payload:
       ```json
       {
         "prefix": "10.50.0.0/16",
         "status": "container",
         "description": "Bloque padre NetPulse Self-Service"
       }
       ```

### 1.2 Reserva Durante `VALIDATING`

1. **Obtener ID del VLAN Group**:
   - `GET /api/ipam/vlan-groups/?slug={NETBOX_VLAN_GROUP_SLUG}`
   - Extraer `results[0].id`. Si no existe o `count == 0`, fallar con error explícito de configuración/bootstrap.
2. **Asignar siguiente VLAN libre en rango `100–999`**:
   - `POST /api/ipam/vlan-groups/{vlan_group_id}/available-vlans/`
   - Payload:
     ```json
     {
       "name": "np-{tenant}-{environment}-{short_req_id}",
       "status": "active",
       "description": "request_id={request_id} | {description}"
     }
     ```
   - Respuesta esperada (`201 Created`): objeto con `id` (`netbox_vlan_object_id`) y `vid` (`vlan_id`).
   - Si HTTP `400`/`409` por agotamiento (`no available VLANs`), transicionar a `FAILED` sin recursos reservados.
3. **Obtener ID del Prefijo Padre (`10.50.0.0/16`)**:
   - `GET /api/ipam/prefixes/?prefix={NETBOX_PARENT_PREFIX}`
   - Extraer `results[0].id`.
4. **Asignar siguiente prefijo libre (`/24` o `/26`)**:
   - `POST /api/ipam/prefixes/{parent_prefix_id}/available-prefixes/`
   - Payload:
     ```json
     {
       "prefix_length": 24,
       "status": "active",
       "vlan": 42,
       "description": "request_id={request_id} | {tenant}/{environment}"
     }
     ```
   - Respuesta esperada (`201 Created`): objeto (o lista con 1 elemento) con `id` (`netbox_prefix_object_id`) y `prefix` (ej. `"10.50.0.0/24"`).
   - **Regla de rollback parcial**: Si este paso falla después de haber creado la VLAN en el paso 2, el cliente DEBE invocar inmediatamente `DELETE /api/ipam/vlans/{netbox_vlan_object_id}/` antes de marcar `FAILED`.

### 1.3 Rollback Compensatorio y Desaprovisionamiento

Orden obligatorio de liberación para respetar dependencias referenciales:
1. Si `netbox_prefix_object_id` no es nulo:
   - `DELETE /api/ipam/prefixes/{netbox_prefix_object_id}/`
   - Códigos válidos como éxito idempotente: `204 No Content` y `404 Not Found`.
2. Si `netbox_vlan_object_id` no es nulo:
   - `DELETE /api/ipam/vlans/{netbox_vlan_object_id}/`
   - Códigos válidos como éxito idempotente: `204 No Content` y `404 Not Found`.

Si cualquiera de las dos llamadas retorna `5xx`, error de red o timeout, marcar `rollback_status = 'ROLLBACK_FAILED'` (o mantener estado para reintento en desaprovisionamiento) y emitir log JSON nivel `CRITICAL` con `request_id`.

---

## 2. Contrato Ansible IaC (`ansible-runner` -> `target-edge-node`)

### 2.1 Inventario y Conexión

- Inventario: `ansible/inventory/hosts.yml` con host `target-edge-node`:
  - `ansible_host: target-edge-node`
  - `ansible_user: netops`
  - `ansible_ssh_private_key_file: /app/ansible/.ssh/id_ed25519` (inyectado vía `ANSIBLE_SSH_KEY_PATH`)
  - `ansible_become: true`
  - `ansible_become_method: sudo`
- Configuración (`ansible/ansible.cfg`): `host_key_checking = False` (entorno de laboratorio efímero controlado), `timeout = 30`, `stdout_callback = default`.
- Timeout global de ejecución en backend: `ANSIBLE_TIMEOUT_SECONDS=120`.

### 2.2 Contrato de `playbooks/provision_vlan.yml`

**`extravars` obligatorias recibidas desde `ansible-runner`**:

| Variable | Tipo | Ejemplo | Descripción |
|----------|------|---------|-------------|
| `request_id` | `string` | `"9b1deb4d-..."` | Identificador de correlación para trazabilidad |
| `vlan_id` | `integer` | `100` | VLAN ID (`100–999`) |
| `ip_prefix` | `string` | `"10.50.0.0/24"` | Prefijo CIDR asignado |
| `gateway_ip` | `string` | `"10.50.0.1"` | Primera IP útil del prefijo |
| `prefix_length` | `integer` | `24` | Longitud de máscara (`24` o `26`) |
| `parent_interface` | `string` | `"eth0"` | Interfaz padre en `target-edge-node` |
| `tenant` | `string` | `"payments"` | Tenant solicitante |
| `environment` | `string` | `"dev"` | Entorno destino |

**Operaciones idempotentes requeridas en `target-edge-node`**:
1. Validar existencia previa de `{{ parent_interface }}.{{ vlan_id }}` mediante `ip link show dev {{ parent_interface }}.{{ vlan_id }}` (`failed_when: false`, `changed_when: false`).
2. Crear subinterfaz `ip link add link {{ parent_interface }} name {{ parent_interface }}.{{ vlan_id }} type vlan id {{ vlan_id }}` únicamente cuando el paso 1 indique ausencia (`rc != 0`).
3. Levantar interfaz (`ip link set dev {{ parent_interface }}.{{ vlan_id }} up`) únicamente si no está `UP`.
4. Verificar si `{{ gateway_ip }}/{{ prefix_length }}` ya está asignado (`ip -o -4 addr show dev {{ parent_interface }}.{{ vlan_id }}`) y ejecutar `ip addr add {{ gateway_ip }}/{{ prefix_length }} dev {{ parent_interface }}.{{ vlan_id }}` solo si falta.
5. Aplicar reglas de aislamiento/enrutamiento usando `ansible.builtin.iptables` con `state: present` y comentario único `netpulse-vlan-{{ vlan_id }}` (ej. permitir tráfico establecido/relacionado y enrutamiento controlado para `{{ ip_prefix }}` en `{{ parent_interface }}.{{ vlan_id }}`, aislando tráfico no autorizado entre subredes de distintos tenants).

**Invariante de Idempotencia**:
- Segunda ejecución consecutiva con idénticas `extravars`: `rc == 0`, `changed == 0` (o sin duplicación), exactamente 1 subinterfaz `eth0.<vlan_id>` y exactamente 1 juego de reglas `iptables` con comentario `netpulse-vlan-{{ vlan_id }}`.

### 2.3 Contrato de `playbooks/deprovision_vlan.yml`

**`extravars` obligatorias**:

| Variable | Tipo | Ejemplo | Descripción |
|----------|------|---------|-------------|
| `request_id` | `string` | `"9b1deb4d-..."` | Identificador de correlación |
| `vlan_id` | `integer` | `100` | VLAN ID (`100–999`) |
| `ip_prefix` | `string` | `"10.50.0.0/24"` | Prefijo CIDR a desasociar |
| `gateway_ip` | `string` | `"10.50.0.1"` | Gateway configurado |
| `parent_interface` | `string` | `"eth0"` | Interfaz padre |

**Operaciones idempotentes en orden inverso**:
1. Eliminar reglas `iptables` mediante `ansible.builtin.iptables` con `state: absent` coincidiendo exactamente con los parámetros y comentario `netpulse-vlan-{{ vlan_id }}`.
2. Verificar existencia de `{{ parent_interface }}.{{ vlan_id }}` (`ip link show dev ...`, `failed_when: false`, `changed_when: false`).
3. Si existe (`rc == 0`), ejecutar `ip link del dev {{ parent_interface }}.{{ vlan_id }}`. Si no existe, omitir la tarea sin error.

### 2.4 Contrato de Retorno hacia `app/services/ansible_service.py`

`ansible-runner` retorna un objeto estructurado:
- `runner_status`: `"successful" | "failed" | "timeout" | "canceled"`
- `return_code`: entero (`0` en éxito; distinto de `0` en fallo; `None` si timeout)
- `stdout`: texto completo capturado del archivo `stdout` generado por `ansible-runner`
- `stderr`: texto completo de `stderr` (más mensaje de timeout si excede `ANSIBLE_TIMEOUT_SECONDS`)
- `started_at`, `finished_at`, `duration_seconds`: marcas UTC y duración para persistir en `execution_logs` e histograma Prometheus.
