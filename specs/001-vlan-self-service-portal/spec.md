# Feature Specification: NetPulse-Provisioner — Portal de Aprovisionamiento Self-Service & IaC

**Feature Branch**: `001-vlan-self-service-portal`

**Created**: 2026-12-05

**Status**: Draft

**Input**: User description: "Portal de Aprovisionamiento Self-Service & IaC para aprovisionamiento y desaprovisionamiento idempotente de VLANs y subredes con RBAC (`developer`/`sre_admin`), JWT, máquina de estados auditada, integración con NetBox como fuente de verdad, ejecución de playbooks Ansible en `target-edge-node`, rollback compensatorio automático, portal web ligero con progreso en tiempo real y observabilidad nativa (logs JSON con `request_id` y métricas Prometheus en `GET /metrics`)."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Aprovisionamiento Self-Service de VLAN y Subred por Desarrollador (Priority: P1)

Como usuario con rol `developer`, quiero iniciar sesión en el portal, solicitar un nuevo segmento de red especificando `tenant`/`environment`, descripción y tamaño de subred (`/24` o `/26`), y recibir automáticamente una VLAN y un prefijo IP aprovisionados en el nodo destino, para disponer de conectividad aislada sin abrir tickets manuales a operaciones.

**Why this priority**: Es el flujo de negocio principal (MVP) del portal self-service; sin él la plataforma no entrega su propuesta de valor central.

**Independent Test**: Se puede probar de forma independiente autenticándose como `developer`, enviando una solicitud válida de tamaño `/24` o `/26` y verificando que: (1) la solicitud atraviesa `PENDING -> VALIDATING -> PROVISIONING -> COMPLETED`, (2) se reserva una VLAN disponible (`100–999`) y un prefijo libre en `10.50.0.0/16` en la fuente de verdad de red, (3) se configura `eth0.<vlan_id>` con la primera IP útil como gateway y reglas de aislamiento en `target-edge-node`, y (4) el usuario consulta su recurso y logs en el catálogo propio.

**Acceptance Scenarios**:

1. **Given** un usuario autenticado con rol `developer` con cuota disponible y capacidad libre en NetBox (`VLAN 100–999` y bloque `10.50.0.0/16`), **When** envía una solicitud con `tenant`, `environment`, `description` y tamaño `/24`, **Then** el sistema genera un `request_id` único, persiste la solicitud en estado `PENDING` y responde inmediatamente confirmando la recepción.
2. **Given** una solicitud en estado `PENDING`, **When** el flujo avanza a `VALIDATING`, **Then** el sistema valida políticas/cuotas, reserva en NetBox el siguiente ID de VLAN disponible en `100–999` (en el VLAN Group configurado, estado `active`), solicita el siguiente prefijo libre `/24` dentro de `10.50.0.0/16` y registra ambos recursos asignados junto con la transición en el historial de auditoría.
3. **Given** una solicitud en estado `VALIDATING` con VLAN ID y prefijo confirmados por NetBox, **When** transiciona a `PROVISIONING`, **Then** el sistema ejecuta de forma asíncrona el aprovisionamiento idempotente contra `target-edge-node` creando `eth0.<vlan_id>`, asignando como gateway la primera IP útil del prefijo y aplicando las reglas básicas de aislamiento/enrutamiento.
4. **Given** una ejecución de aprovisionamiento finalizada exitosamente (`rc == 0`), **When** concluye el proceso, **Then** el sistema persiste la salida completa (`stdout`/`stderr`) y marca de tiempo UTC, transiciona la solicitud a `COMPLETED` y muestra el recurso asignado en el catálogo del `developer`.
5. **Given** un usuario autenticado con rol `developer`, **When** envía una solicitud con tamaño `/26`, **Then** el sistema reserva un prefijo `/26` libre dentro de `10.50.0.0/16` y aprovisiona la subinterfaz correspondiente con la primera IP útil de ese `/26` como gateway.

---

### User Story 2 - Control de Acceso RBAC y Auditoría Global para SRE Admin (Priority: P1)

Como `sre_admin`, quiero que todo acceso al portal y a la API esté autenticado y regido estrictamente por roles (`developer` vs `sre_admin`), de modo que los desarrolladores solo gestionen sus propios recursos mientras yo dispongo de visibilidad total del inventario, auditoría histórica completa, capacidades de aprobación/gestión global y acceso a métricas operativas.

**Why this priority**: Es un requisito inmutable de seguridad Zero-Trust (Principio III de la constitución) y trazabilidad (Principio II); ningún entorno productivo ni de laboratorio puede habilitar aprovisionamiento sin aislamiento de permisos.

**Independent Test**: Se puede probar independientemente creando solicitudes bajo dos usuarios `developer` distintos y un `sre_admin`, verificando que cada `developer` solo ve sus propios registros y recibe rechazo de autorización al intentar acceder a recursos ajenos, a la auditoría global o al desaprovisionamiento, mientras `sre_admin` visualiza todo el inventario, transiciones UTC y logs completos.

**Acceptance Scenarios**:

1. **Given** una petición sin token de autenticación válido o con un token expirado/alterado, **When** intenta consultar o modificar cualquier recurso protegido del portal o API, **Then** el sistema rechaza la petición indicando falta de autenticación sin exponer datos internos.
2. **Given** dos usuarios `developer` (A y B) donde A creó una solicitud de VLAN, **When** B consulta el listado de solicitudes o solicita el detalle/logs del `request_id` de A, **Then** B no ve la solicitud de A en su listado y recibe un rechazo de autorización al intentar acceder directamente al recurso de A.
3. **Given** un usuario autenticado con rol `developer`, **When** intenta ejecutar una acción de desaprovisionamiento, aprobar/forzar una solicitud ajena o acceder a la vista global de auditoría, **Then** el sistema deniega la operación y registra el intento en los logs de auditoría.
4. **Given** un usuario autenticado con rol `sre_admin`, **When** consulta el inventario global y la auditoría del sistema, **Then** visualiza todas las solicitudes de todos los usuarios junto con su historial completo de transiciones de estado, usuarios responsables, timestamps UTC, VLAN ID, prefijo IP y salida completa de ejecución.
5. **Given** una solicitud pendiente de intervención o revisión administrativa, **When** un `sre_admin` ejecuta la acción de aprobación o gestión forzada autorizada, **Then** el sistema registra la identidad del `sre_admin` en la auditoría y permite continuar el flujo de forma controlada.

---

### User Story 3 - Rollback Compensatorio Automático e Idempotencia ante Fallos (Priority: P2)

Como `sre_admin` y operador de plataforma, quiero que cualquier fallo durante la validación o el aprovisionamiento del nodo destino revierta automáticamente los recursos reservados en NetBox y que cualquier reintento de aprovisionamiento sea estrictamente idempotente, para evitar fugas de VLANs/IPs huérfanas y corrupción de configuración en el nodo destino.

**Why this priority**: Protege la consistencia entre la fuente de verdad (NetBox), la base de datos de auditoría y el plano de red real; cumple directamente los Principios I y II de la constitución.

**Independent Test**: Se puede probar induciendo fallos controlados (error/timeout del nodo destino o fallo al asignar prefijo tras crear la VLAN) y comprobando que la solicitud termina en `FAILED` con causa registrada y 0 recursos huérfanos en NetBox; además, ejecutando dos veces el aprovisionamiento con los mismos parámetros y verificando 0 errores y 0 duplicados en `target-edge-node`.

**Acceptance Scenarios**:

1. **Given** una solicitud en `VALIDATING` donde NetBox creó la VLAN pero falla la reserva del prefijo libre en `10.50.0.0/16`, **When** ocurre el error de asignación, **Then** el sistema ejecuta un rollback compensatorio eliminando la VLAN recién creada en NetBox, transiciona la solicitud a `FAILED` y persiste el motivo exacto del fallo en auditoría.
2. **Given** una solicitud en `PROVISIONING` con VLAN y prefijo ya reservados en NetBox, **When** la ejecución de `provision_vlan.yml` finaliza con código de retorno distinto de cero (`rc != 0`) o excede el tiempo máximo permitido (timeout), **Then** el sistema guarda `stdout`/`stderr` y el error exacto, transiciona la solicitud a `FAILED` y elimina automáticamente tanto el prefijo como la VLAN recién reservados en NetBox.
3. **Given** una VLAN ya aprovisionada correctamente en `target-edge-node`, **When** se vuelve a ejecutar `provision_vlan.yml` con los mismos parámetros (`vlan_id`, prefijo y gateway), **Then** la ejecución converge sin errores (`rc == 0`), sin duplicar la subinterfaz `eth0.<vlan_id>` y sin duplicar reglas de firewall.

---

### User Story 4 - Desaprovisionamiento Controlado (Decommissioning) por SRE Admin (Priority: P2)

Como `sre_admin`, quiero dar de baja de forma controlada una VLAN previamente aprovisionada para limpiar la subinterfaz y reglas en el nodo destino y liberar la VLAN y el prefijo IP en NetBox, conservando siempre el registro histórico completo para auditoría.

**Why this priority**: Cierra el ciclo de vida completo de los recursos de red y evita el agotamiento del rango `100–999` y del bloque `10.50.0.0/16`.

**Independent Test**: Se puede probar tomando una solicitud en estado `COMPLETED`, invocando la baja como `sre_admin` y verificando que `deprovision_vlan.yml` limpia `eth0.<vlan_id>` y sus reglas en `target-edge-node`, que NetBox libera el prefijo y la VLAN para futuras asignaciones y que la base de datos conserva el historial completo en estado `DEPROVISIONED`.

**Acceptance Scenarios**:

1. **Given** una solicitud existente en estado `COMPLETED` y un usuario autenticado con rol `sre_admin`, **When** el `sre_admin` solicita el desaprovisionamiento del recurso, **Then** el sistema transiciona el registro a `DEPROVISIONING`, registra al `sre_admin` y el timestamp UTC en auditoría, y lanza `deprovision_vlan.yml` contra `target-edge-node`.
2. **Given** una ejecución exitosa de `deprovision_vlan.yml` (`rc == 0`), **When** finaliza la limpieza en el nodo destino, **Then** el sistema elimina el prefijo IP y la VLAN asignados en NetBox, persiste los logs completos de ejecución y actualiza el estado del registro a `DEPROVISIONED` manteniendo intacto todo el historial previo.
3. **Given** una subinterfaz `eth0.<vlan_id>` que ya fue eliminada previamente en `target-edge-node`, **When** se reintenta `deprovision_vlan.yml` para el mismo recurso, **Then** la operación converge sin errores ni efectos secundarios y permite completar la liberación en NetBox.
4. **Given** una solicitud en estado distinto de `COMPLETED` (por ejemplo `PENDING`, `PROVISIONING`, `FAILED` o ya `DEPROVISIONED`), **When** un `sre_admin` intenta iniciar su desaprovisionamiento estándar, **Then** el sistema rechaza la transición inválida indicando el estado actual del recurso (salvo reintento controlado de un `DEPROVISIONING` fallido).

---

### User Story 5 - Portal Web Interactivo y Observabilidad Operativa (Priority: P3)

Como `developer` o `sre_admin`, quiero utilizar un portal web ligero para iniciar sesión según mi rol, enviar solicitudes, ver el progreso actualizado automáticamente en una tabla y abrir un panel/modal con la salida de ejecución de Ansible; y como equipo SRE quiero recolectar métricas Prometheus y logs JSON correlacionados con `request_id` para monitorear la salud operativa del servicio.

**Why this priority**: Aporta la experiencia self-service accesible sin necesidad de clientes CLI/API y habilita monitoreo continuo y diagnóstico rápido en producción/laboratorio (Principio IV).

**Independent Test**: Se puede probar abriendo el portal web, iniciando sesión con ambos roles, creando una solicitud desde el formulario, observando la transición automática de estado sin recargar la página, abriendo el modal de logs de ejecución y consultando `GET /metrics` junto con la salida de logs JSON del servicio.

**Acceptance Scenarios**:

1. **Given** un usuario en la pantalla de acceso del portal web, **When** se autentica con credenciales de `developer` o `sre_admin`, **Then** el portal adapta sus controles al rol autenticado (mostrando el formulario de solicitud y recursos propios al `developer`, y añadiendo inventario global, auditoría, controles de baja y métricas operativas al `sre_admin`).
2. **Given** una solicitud recién enviada desde el formulario del portal, **When** la solicitud progresa en segundo plano a través de `PENDING -> VALIDATING -> PROVISIONING -> COMPLETED | FAILED`, **Then** la tabla de solicitudes actualiza automáticamente el estado y los recursos asignados (`VLAN ID`, prefijo IP) sin requerir recarga manual.
3. **Given** una solicitud en ejecución o finalizada en la tabla del portal, **When** un usuario autorizado abre el panel/modal de logs de esa solicitud, **Then** visualiza la salida de ejecución en curso o final (`stdout`/`stderr`), el `request_id`, las transiciones de estado y sus marcas de tiempo UTC.
4. **Given** tráfico normal y fallos simulados en el portal, **When** un sistema de monitoreo consulta `GET /metrics` y revisa los logs del backend, **Then** `GET /metrics` entrega métricas en formato Prometheus (latencia de aprovisionamiento, conteo de solicitudes por estado y rol, conteo de fallos IaC) y cada línea de log está en JSON estructurado incluyendo el `request_id` correspondiente.

---

### Edge Cases

- **Agotamiento de rango VLAN o espacio IP**: ¿Qué ocurre si todas las VLANs del rango `100–999` están ocupadas o no queda ningún bloque contiguo `/24` o `/26` libre en `10.50.0.0/16`? El sistema DEBE fallar en `VALIDATING`, revertir cualquier reserva parcial en NetBox, marcar la solicitud como `FAILED` con un mensaje claro de capacidad agotada y registrar la auditoría.
- **Solicitudes concurrentes simultáneas**: ¿Qué ocurre cuando dos usuarios solicitan una VLAN al mismo instante? El sistema DEBE garantizar exclusión mutua o resolución segura de conflictos frente a NetBox para que nunca se asigne el mismo `VLAN ID` ni el mismo prefijo IP a dos solicitudes distintas.
- **Fallo de conectividad o timeout hacia NetBox**: Si NetBox no responde o devuelve error durante `VALIDATING`, la solicitud DEBE pasar a `FAILED` con causa registrada sin avanzar a `PROVISIONING`. Si NetBox falla durante el rollback compensatorio, el sistema DEBE registrar una alerta crítica en logs JSON con el `request_id`, marcar el estado de rollback como `ROLLBACK_FAILED` en auditoría y exponer la anomalía al `sre_admin` para remediación.
- **Fallo de conectividad, credenciales o timeout en `target-edge-node`**: Si `ansible-runner` excede el timeout configurado o no puede conectar con `target-edge-node`, la ejecución DEBE abortarse limpiamente, persistir la salida capturada hasta el momento, pasar la solicitud a `FAILED` y disparar el rollback compensatorio en NetBox.
- **Validación de entrada y cuotas**: Si un `developer` envía un tamaño de subred distinto de `/24` o `/26`, deja vacíos `tenant`/`environment`/`description`, o supera su cuota activa de VLANs permitidas, el sistema DEBE rechazar la solicitud con un error descriptivo de validación o cuota sin crear recursos en NetBox.
- **Fallo parcial en desaprovisionamiento**: Si `deprovision_vlan.yml` falla en `target-edge-node`, el sistema NO DEBE liberar todavía la VLAN ni el prefijo en NetBox (para evitar que se reasignen mientras siguen activos en el nodo), DEBE registrar el error en auditoría y permitir al `sre_admin` reintentar el desaprovisionamiento de manera segura e idempotente.
- **Token JWT expirado en sesión web activa**: Si el JWT expira mientras el portal realiza actualizaciones automáticas de la tabla, el portal DEBE detener el refresco, notificar al usuario y redirigir a la pantalla de login sin quedar en bucle de errores.

## Requirements *(mandatory)*

### Functional Requirements

#### Autenticación, Autorización y Seguridad (RBAC / Zero-Trust)

- **FR-001**: El sistema DEBE exigir autenticación mediante tokens JWT firmados para todas las operaciones de solicitud, consulta de inventario, auditoría, aprobación y desaprovisionamiento, permitiendo acceso sin token únicamente al inicio de sesión, a la comprobación básica de salud y al endpoint `GET /metrics` destinado a recolección interna de métricas.
- **FR-002**: El sistema DEBE reconocer y aplicar estrictamente dos roles diferenciados:
  - `developer`: puede autenticarse, enviar solicitudes de aprovisionamiento, listar sus propias solicitudes/recursos y consultar los detalles, transiciones y logs de ejecución únicamente de sus propias solicitudes.
  - `sre_admin`: posee todos los permisos de `developer` más visibilidad global del inventario de todos los usuarios, acceso completo al registro de auditoría, aprobación/gestión global de solicitudes, ejecución de desaprovisionamiento y visualización de métricas operativas.
- **FR-003**: El sistema DEBE rechazar toda operación en la que un `developer` intente leer, modificar o eliminar recursos pertenecientes a otro usuario, o invocar acciones reservadas a `sre_admin`, registrando el intento denegado con el `request_id` y la identidad del usuario.
- **FR-004**: El sistema NO DEBE contener secretos, contraseñas, llaves SSH ni tokens de integración embebidos en el código fuente o configuraciones versionadas; todas las credenciales y parámetros sensibles DEBEN cargarse externamente mediante configuración de entorno.

#### Solicitud de Aprovisionamiento y Fuente de Verdad (NetBox)

- **FR-005**: El sistema DEBE permitir enviar solicitudes de aprovisionamiento que capturen obligatoriamente: `tenant`, `environment`, `description` y tamaño de subred deseado (`subnet_size`), aceptando únicamente los valores `/24` o `/26`.
- **FR-006**: Al recibir una solicitud válida y autenticada, el sistema DEBE generar un identificador de correlación único (`request_id`), persistir inmediatamente la solicitud en estado `PENDING` en la base de datos con marca de tiempo UTC y devolver el `request_id` al solicitante.
- **FR-007**: Al transicionar de `PENDING` a `VALIDATING`, el sistema DEBE verificar las políticas vigentes y que el solicitante/tenant no exceda la cuota configurable de segmentos activos antes de reservar recursos externos.
- **FR-008**: Durante la fase `VALIDATING`, el sistema DEBE consultar NetBox para localizar el siguiente `VLAN ID` libre dentro del rango `100–999` perteneciente al VLAN Group configurado, crear/reservar la VLAN en estado `active` y solicitar la asignación automática del siguiente prefijo libre (`available-prefixes`) del tamaño solicitado (`/24` o `/26`) dentro del bloque padre `10.50.0.0/16`.
- **FR-009**: El sistema DEBE calcular la dirección IP de gateway del segmento como la primera dirección IP útil del prefijo asignado por NetBox y persistir el `VLAN ID`, el prefijo CIDR y la IP de gateway junto a la solicitud antes de pasar a `PROVISIONING`.

#### Máquina de Estados, Ejecución IaC Idempotente y Rollback

- **FR-010**: Toda solicitud de aprovisionamiento DEBE seguir estrictamente la máquina de estados `PENDING -> VALIDATING -> PROVISIONING -> COMPLETED | FAILED`, rechazando cualquier transición fuera de las permitidas.
- **FR-011**: Durante la fase `PROVISIONING`, el sistema DEBE ejecutar en segundo plano el playbook idempotente `provision_vlan.yml` contra `target-edge-node` con los parámetros confirmados (`vlan_id`, prefijo IP, gateway IP, `tenant`/`environment`), creando la subinterfaz `eth0.<vlan_id>`, asignando la IP de gateway y aplicando reglas básicas de aislamiento y enrutamiento.
- **FR-012**: Los playbooks `provision_vlan.yml` y `deprovision_vlan.yml` DEBEN ser estrictamente idempotentes: ejecuciones múltiples consecutivas con los mismos parámetros DEBEN converger al mismo estado final en `target-edge-node` sin retornar error y sin duplicar subinterfaces (`eth0.<vlan_id>`) ni reglas de firewall.
- **FR-013**: Cuando la ejecución de aprovisionamiento finaliza con código de retorno `rc == 0`, el sistema DEBE persistir las salidas `stdout` y `stderr`, registrar la transición a `COMPLETED` con marca de tiempo UTC y reflejar el recurso como activo.
- **FR-014**: Cuando falla la validación/reserva en NetBox o la ejecución de aprovisionamiento retorna `rc != 0` o agota su tiempo de espera (timeout), el sistema DEBE transicionar la solicitud a `FAILED`, persistir la causa exacta del fallo y toda la salida capturada (`stdout`/`stderr`), y ejecutar automáticamente un rollback compensatorio en NetBox eliminando la VLAN y el prefijo recién reservados para evitar recursos huérfanos. Si el propio rollback compensatorio falla, el sistema DEBE registrar una alerta crítica correlacionada con `request_id` y marcar `rollback_status` como `ROLLBACK_FAILED` para remediación por un `sre_admin`.
- **FR-015**: Cada transición de estado (tanto de aprovisionamiento como de desaprovisionamiento) DEBE quedar persistida como un registro de auditoría inmutable que incluya `request_id`, estado origen, estado destino, usuario/actor responsable, recurso asignado (`VLAN ID` y prefijo IP), salida de ejecución asociada cuando aplique, motivo/error y marca de tiempo en UTC.

#### Desaprovisionamiento Controlado (Decommissioning)

- **FR-016**: El sistema DEBE permitir exclusivamente al rol `sre_admin` iniciar el desaprovisionamiento controlado de una VLAN aprovisionada en estado `COMPLETED` (o reintentar un desaprovisionamiento cuyo intento previo terminó en `FAILED` desde `DEPROVISIONING`), transicionando el registro a `DEPROVISIONING`.
- **FR-017**: Durante `DEPROVISIONING`, el sistema DEBE ejecutar primero el playbook idempotente `deprovision_vlan.yml` contra `target-edge-node` para eliminar la subinterfaz `eth0.<vlan_id>` y sus reglas de firewall/enrutamiento asociadas; solo tras confirmar `rc == 0` DEBE liberar el prefijo IP y la VLAN correspondientes en NetBox. Si `deprovision_vlan.yml` falla o excede el timeout, la solicitud DEBE transicionar a `FAILED` sin liberar aún los recursos en NetBox, habilitando un reintento seguro por `sre_admin`.
- **FR-018**: Al completarse la limpieza en `target-edge-node` y la liberación en NetBox, el sistema DEBE transicionar la solicitud a `DEPROVISIONED`, persistir las salidas `stdout`/`stderr` y conservar de forma permanente todo el historial de auditoría en base de datos sin borrar registros pasados.

#### Portal Web Self-Service y Gestión SRE

- **FR-019**: El sistema DEBE ofrecer un portal web ligero con inicio de sesión autenticado por rol (`developer` / `sre_admin`), adaptando las vistas y acciones disponibles según los permisos del usuario autenticado.
- **FR-020**: El portal web DEBE incluir un formulario de solicitud de aprovisionamiento con validación interactiva de campos obligatorios (`tenant`, `environment`, `description` y selector `/24` o `/26`) y mensajes claros de confirmación o error.
- **FR-021**: El portal web DEBE mostrar una tabla de solicitudes (propias para `developer`, inventario completo para `sre_admin`) con actualización automática del estado en curso (`PENDING`, `VALIDATING`, `PROVISIONING`, `COMPLETED`, `FAILED`, `DEPROVISIONING`, `DEPROVISIONED`), mostrando `request_id`, `tenant`/`environment`, `VLAN ID`, prefijo asignado, solicitante y marca de tiempo UTC.
- **FR-022**: El portal web DEBE proporcionar un modal o panel dedicado por solicitud donde los usuarios autorizados puedan inspeccionar la salida en vivo o final (`stdout`/`stderr`) de la ejecución de `ansible-runner`, junto con el historial de transiciones de estado; para `sre_admin`, el portal DEBE incluir además acciones de aprobación/gestión global, desaprovisionamiento con confirmación explícita y resumen de métricas operativas.

#### Observabilidad y Operación

- **FR-023**: El servicio backend DEBE emitir todos sus registros operativos en formato JSON estructurado incluyendo obligatoriamente el campo `request_id` para correlacionar peticiones HTTP, transiciones de base de datos, llamadas a NetBox y ejecuciones IaC.
- **FR-024**: El servicio backend DEBE exponer un endpoint `GET /metrics` en formato compatible con Prometheus que publique, como mínimo: latencia de aprovisionamiento, conteo total de solicitudes desglosado por estado y rol, y conteo de fallos de ejecución IaC.
- **FR-025**: El sistema DEBE contemplar scripts operativos defensivos (`bootstrap_netbox.sh`, `healthcheck.sh`, `backup_audit.sh`) para inicializar los recursos base en NetBox (VLAN Group `100–999` y bloque padre `10.50.0.0/16`), verificar la salud integral de la pila y respaldar los registros de auditoría.

### Key Entities *(include if feature involves data)*

- **Usuario (`User`)**: Representa una identidad autenticada del portal. Atributos clave: identificador único, nombre de usuario, rol (`developer` o `sre_admin`), estado activo y cuota máxima de segmentos activos permitidos.
- **Solicitud de Aprovisionamiento (`ProvisioningRequest`)**: Representa el ciclo de vida completo de un segmento de red solicitado. Atributos clave: `request_id` (identificador de correlación único), `requester_id`, `tenant`, `environment`, `description`, `subnet_size` (`/24` o `/26`), `status` (`PENDING`, `VALIDATING`, `PROVISIONING`, `COMPLETED`, `FAILED`, `DEPROVISIONING`, `DEPROVISIONED`), `vlan_id` (`100–999`), `ip_prefix` (dentro de `10.50.0.0/16`), `gateway_ip`, referencias de NetBox (`netbox_vlan_id`, `netbox_prefix_id`), `error_message`, `rollback_status`, `created_at_utc` y `updated_at_utc`.
- **Auditoría de Transición de Estado (`StateTransitionAudit`)**: Registro inmutable de cada cambio de estado de una solicitud. Atributos clave: `id`, `request_id`, `from_state`, `to_state`, `actor_username`, `actor_role`, `vlan_id`, `ip_prefix`, `reason`, `timestamp_utc`. Relación N:1 con `ProvisioningRequest`.
- **Registro de Ejecución IaC (`ExecutionLog`)**: Evidencia persistida de cada invocación de automatización sobre el nodo destino. Atributos clave: `id`, `request_id`, `operation_type` (`provision` o `deprovision`), `playbook_name` (`provision_vlan.yml` o `deprovision_vlan.yml`), `return_code`, `stdout`, `stderr`, `started_at_utc`, `finished_at_utc`, `duration_seconds`. Relación N:1 con `ProvisioningRequest`.
- **Recurso de Red en Fuente de Verdad (`NetworkAllocation`)**: Proyección lógica del recurso reservado en NetBox (VLAN en VLAN Group configurado y Prefijo IP en `10.50.0.0/16`) y su materialización en `target-edge-node` (subinterfaz `eth0.<vlan_id>`, IP de gateway y reglas de aislamiento/enrutamiento).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Un usuario con rol `developer` puede autenticarse, enviar una solicitud de segmento de red (`/24` o `/26`) y obtener el segmento aprovisionado de extremo a extremo en menos de 2 minutos en condiciones normales de operación.
- **SC-002**: El 100% de las solicitudes fallidas durante la validación o la configuración del nodo destino ejecutan rollback compensatorio automático, garantizando 0 VLANs huérfanas y 0 prefijos IP huérfanos en la fuente de verdad de red tras un fallo.
- **SC-003**: El 100% de los intentos de acceso sin autenticación o fuera de los permisos del rol (`developer` accediendo a recursos de otro usuario, auditoría global o desaprovisionamiento) son rechazados de forma determinista y quedan registrados para auditoría.
- **SC-004**: Ejecutar de forma consecutiva (2 o más veces) el aprovisionamiento o el desaprovisionamiento para el mismo segmento de red finaliza con 0 errores en el 100% de las ejecuciones y produce 0 subinterfaces duplicadas y 0 reglas de firewall duplicadas en el nodo destino.
- **SC-005**: El 100% de las solicitudes y sus transiciones de estado quedan trazadas con usuario responsable, recursos asignados, marcas de tiempo UTC y salida completa de ejecución recuperables mediante `request_id` en menos de 5 segundos.
- **SC-006**: Un `sre_admin` puede desaprovisionar un segmento activo logrando la limpieza completa en el nodo destino y la liberación reutilizable del recurso en la fuente de verdad en menos de 2 minutos, preservando el 100% del historial de auditoría previo.
- **SC-007**: El portal web refleja automáticamente las transiciones de estado de las solicitudes activas en un plazo máximo de 5 segundos sin recarga manual de la página y permite abrir los logs de ejecución en un máximo de 1 clic desde la tabla principal.
- **SC-008**: El 100% de los eventos de log emitidos durante el procesamiento de solicitudes contienen un `request_id` válido y las métricas de latencia de aprovisionamiento, conteo de solicitudes por estado/rol y fallos de ejecución IaC permanecen disponibles de forma continua para recolección automatizada.

## Assumptions

- **Flujo de aprobación vs autoservicio directo**: Por defecto, las solicitudes válidas de un `developer` que cumplen políticas y cuota progresan automáticamente (`PENDING -> VALIDATING -> PROVISIONING -> COMPLETED | FAILED`) para habilitar autoservicio sin fricción. El rol `sre_admin` dispone además de capacidades administrativas para aprobar solicitudes retenidas por política (si se activa modo de aprobación manual por entorno, por ejemplo `prod`), reintentar/gestionar solicitudes y ejecutar desaprovisionamiento global.
- **Política de cuotas por defecto**: Se asume una cuota configurable por defecto (por ejemplo, máximo 5 VLANs activas por `developer` o `tenant`) definida mediante configuración de entorno para evitar consumo accidental del rango `100–999`.
- **Inicialización de la fuente de verdad (NetBox)**: Se asume que antes de recibir solicitudes el entorno ejecuta la inicialización base (`bootstrap_netbox.sh`) que garantiza la existencia del VLAN Group para el rango `100–999` y del prefijo padre `10.50.0.0/16` en NetBox.
- **Gestión de identidades en v1**: Para el alcance inicial (entorno local contenerizado y demostración end-to-end), las cuentas iniciales para los roles `developer` y `sre_admin` se gestionan localmente mediante credenciales sembradas de forma segura vía configuración de entorno (sin integración con proveedores externos SSO/LDAP/OIDC en v1).
- **Alcance de red en v1**: El aprovisionamiento en v1 opera sobre un único nodo destino (`target-edge-node`) creando subinterfaces `eth0.<vlan_id>`, configurando la primera IP útil como gateway y aplicando reglas básicas de aislamiento/enrutamiento local; la orquestación multi-nodo, enrutamiento dinámico (BGP/OSPF) y redimensionamiento en caliente de subredes quedan fuera de alcance de v1.
- **Mecanismo de actualización en tiempo real**: El portal web reflejará el progreso y los logs con actualización automática casi en tiempo real; el mecanismo técnico de transporte se seleccionará durante la fase de diseño técnico (`/speckit.plan`).
- **Alineación constitucional**: La arquitectura, decisiones de implementación, límites de recursos locales y compuertas de CI (análisis estático, pruebas con mocks y construcción de contenedores) quedan regidos por `.specify/memory/constitution.md` (v1.0.0) y se detallarán en `/speckit.plan`.
