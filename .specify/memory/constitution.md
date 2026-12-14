<!--
Sync Impact Report (Temporal — eliminar antes del commit final)
================================================================
- Version change: template (unratified) -> 1.0.0
- Ratification date: 2026-12-05
- Last amended date: 2026-12-05
- Modified principles:
  - Principio 1 (plantilla) -> I. Idempotencia Total en Infraestructura como Código (IaC)
  - Principio 2 (plantilla) -> II. Persistencia Estricta, Trazabilidad y Auditoría
  - Principio 3 (plantilla) -> III. Seguridad Zero-Trust (RBAC, JWT y Aislamiento de Secretos)
  - Principio 4 (plantilla) -> IV. Observabilidad Nativa y Resiliencia Operativa
  - Principio 5 (plantilla) -> V. Eficiencia de Recursos Locales y Calidad Automatizada (CI)
- Added sections:
  - Restricciones Técnicas y Estándares de Infraestructura
  - Flujo de Desarrollo y Compuertas de Calidad
  - Gobernanza
- Removed sections: None
- Follow-up TODOs: None
-->

# NetPulse-Provisioner: Portal de Aprovisionamiento Self-Service & IaC Constitution

## Core Principles

### I. Idempotencia Total en Infraestructura como Código (IaC)

Todos los playbooks de Ansible (`provision_vlan.yml`, `deprovision_vlan.yml`) y las operaciones
ejecutadas sobre la red o el nodo destino (`target-edge-node`) DEBEN ser estrictamente idempotentes.

- Ejecutar el aprovisionamiento o desaprovisionamiento múltiples veces con los mismos parámetros
  DEBE converger exactamente al estado deseado sin producir errores.
- Las ejecuciones repetidas NO DEBEN duplicar subinterfaces de red (`eth0.<vlan_id>`) ni reglas de
  firewall en `target-edge-node`.
- Todas las tareas Ansible DEBEN priorizar módulos declarativos o comprobaciones explícitas de
  estado previo; cualquier comando imperativo DEBE declarar condiciones de idempotencia
  verificables (`creates`, `removes`, `changed_when` y `failed_when`).

**Justificación**: La idempotencia garantiza reintentos seguros tras fallos transitorios de red o de
orquestación, evita la deriva de configuración y protege la estabilidad operativa del nodo edge.

### II. Persistencia Estricta, Trazabilidad y Auditoría

Toda solicitud de aprovisionamiento DEBE persistirse en PostgreSQL (`app-db`) y avanzar únicamente
a través de una máquina de estados explícita y auditada:
`PENDING -> VALIDATING -> PROVISIONING -> COMPLETED | FAILED`.

- Ninguna operación DEBE ejecutar cambios de infraestructura sin un registro persistido previamente
  en `app-db`, ni realizar transiciones fuera del grafo de estados definido.
- Cada transición de estado DEBE registrarse en base de datos incluyendo: estado origen y destino,
  salida estándar y de error (`stdout`/`stderr`) completa de `ansible-runner`, usuario solicitante,
  recurso asignado (`VLAN ID` y prefijo IP) y marca de tiempo en formato UTC.
- Ante fallos en `VALIDATING` o `PROVISIONING`, el sistema DEBE registrar el estado `FAILED` con la
  evidencia diagnóstica completa y ejecutar un rollback controlado de los recursos parcialmente
  asignados o configurados.

**Justificación**: Mantener un registro inmutable y auditable de cada cambio permite análisis
post-mortem precisos, cumplimiento normativo y recuperación determinista frente a errores parciales.

### III. Seguridad Zero-Trust (RBAC, JWT y Aislamiento de Secretos)

El acceso al portal y a su API DEBE regirse por principios Zero-Trust, exigiendo autenticación
criptográfica y autorización de mínimo privilegio en cada petición.

- Todos los endpoints protegidos DEBEN exigir autenticación obligatoria mediante tokens JWT
  validados con `PyJWT`.
- El sistema DEBE aplicar control de acceso basado en roles (RBAC) estricto:
  - `developer`: autorizado únicamente para crear solicitudes de aprovisionamiento y consultar el
    estado y detalle de sus propios recursos.
  - `sre_admin`: autorizado para aprobación y gestión global de solicitudes, desaprovisionamiento de
    recursos y consulta de la auditoría completa del sistema.
- Queda terminantemente prohibido (cero tolerancia) hardcodear credenciales, tokens de NetBox,
  llaves SSH, secretos JWT o contraseñas de base de datos en el repositorio.
- Toda configuración sensible DEBE inyectarse exclusivamente mediante variables de entorno; el
  archivo `.env` DEBE permanecer excluido en `.gitignore` y toda variable requerida DEBE documentarse
  con valores de ejemplo no sensibles en `.env.example`.
- Todos los contenedores DEBEN ejecutarse bajo el principio de mínimo privilegio, evitando permisos
  elevados innecesarios y restringiendo capacidades Linux únicamente a las estrictamente requeridas
  por las operaciones de red en `target-edge-node`.

**Justificación**: La separación de roles, la verificación explícita por solicitud y el aislamiento
estricto de secretos minimizan la superficie de ataque y previenen escalaciones de privilegios o
filtraciones en el historial de control de versiones.

### IV. Observabilidad Nativa y Resiliencia Operativa

La plataforma DEBE incorporar telemetría estructurada, métricas estándar y automatización operativa
defensiva desde su diseño inicial.

- El backend FastAPI DEBE emitir logs estructurados en formato JSON que incluyan obligatoriamente un
  identificador de correlación (`request_id`) propagado desde la petición HTTP hasta las operaciones
  en base de datos y las ejecuciones de `ansible-runner`.
- El backend DEBE exponer un endpoint nativo `GET /metrics` instrumentado con `prometheus-client`
  que publique, como mínimo:
  - Latencia de aprovisionamiento.
  - Conteo de solicitudes desglosado por estado y por rol.
  - Conteo de fallos de ejecución IaC.
- Todos los scripts operativos ubicados en `/scripts` (`bootstrap_netbox.sh`, `healthcheck.sh`,
  `backup_audit.sh`) DEBEN escribirse en Bash defensivo con `set -euo pipefail` al inicio del script.

**Justificación**: La trazabilidad correlacionada y las métricas nativas reducen el tiempo medio de
detección y resolución (MTTD/MTTR), mientras que los scripts defensivos previenen fallos silenciosos
durante el arranque, verificación de salud y respaldo de auditoría.

### V. Eficiencia de Recursos Locales y Calidad Automatizada (CI)

El entorno completo DEBE ser reproducible localmente con bajo consumo de recursos y validado por una
canalización de integración continua obligatoria.

- Toda la pila contenerizada definida en `docker-compose.yml` —NetBox en modo ligero con 1 worker,
  PostgreSQL (`app-db`), backend FastAPI y `target-edge-node`— DEBE operar de forma fluida en un
  entorno de desarrollo local sin saturar la memoria RAM del equipo anfitrión.
- Ningún cambio DEBE considerarse completo ni integrarse sin superar todas las verificaciones
  automatizadas en GitHub Actions:
  - Análisis estático de Python con `ruff` y de playbooks Ansible con `ansible-lint`.
  - Pruebas automatizadas con `pytest` empleando mocks de NetBox y Ansible para ejecución rápida y
    determinista.
  - Validación exitosa de la construcción de imágenes Docker de la pila.

**Justificación**: Mantener un consumo acotado en desarrollo local habilita ciclos de iteración
rápidos en equipos estándar, y las compuertas automatizadas de CI impiden regresiones funcionales,
defectos de sintaxis o artefactos Docker rotos.

## Restricciones Técnicas y Estándares de Infraestructura

- **Pila Contenerizada**: `docker-compose.yml` DEBE orquestar de forma reproducible los servicios
  principales: NetBox (configurado en modo ligero con exactamente 1 worker), PostgreSQL (`app-db`),
  backend FastAPI y el nodo destino `target-edge-node`.
- **Automatización IaC**: Los flujos de red DEBEN centralizarse en `provision_vlan.yml` y
  `deprovision_vlan.yml`, invocados mediante `ansible-runner` y orientados a `target-edge-node`
  para la gestión idempotente de subinterfaces (`eth0.<vlan_id>`) y reglas de firewall.
- **Gestión de Secretos y Configuración**: Ningún artefacto versionado DEBE contener secretos reales;
  `.env.example` DEBE mantenerse sincronizado con toda variable de entorno consumida por la pila y
  `.gitignore` DEBE bloquear explícitamente `.env` y llaves privadas SSH.
- **Operación y Mantenimiento**: Los scripts `/scripts/bootstrap_netbox.sh`,
  `/scripts/healthcheck.sh` y `/scripts/backup_audit.sh` DEBEN mantenerse ejecutables, documentados
  y estrictamente bajo `set -euo pipefail`.

## Flujo de Desarrollo y Compuertas de Calidad

Todo diseño, especificación (`/speckit.specify`), plan (`/speckit.plan`) y cambio de código DEBE
cumplir estas compuertas verificables antes de considerarse listo:

1. **Compuerta de Idempotencia IaC**: `ansible-lint` sin errores y verificación de que ejecuciones
   consecutivas de `provision_vlan.yml` y `deprovision_vlan.yml` convergen sin errores ni recursos
   duplicados.
2. **Compuerta de Persistencia y Auditoría**: Pruebas que validen la máquina de estados
   `PENDING -> VALIDATING -> PROVISIONING -> COMPLETED | FAILED`, la persistencia de `stdout`/`stderr`
   de `ansible-runner`, marcas de tiempo UTC y el comportamiento de rollback controlado ante fallos.
3. **Compuerta de Seguridad Zero-Trust**: Pruebas unitarias y de integración de autorización RBAC
   (`developer` vs `sre_admin`), validación JWT con `PyJWT`, verificación de ausencia de secretos
   hardcodeados y cumplimiento de mínimo privilegio en Dockerfiles y Compose.
4. **Compuerta de Observabilidad y Scripts**: Validación de logs JSON con `request_id`, presencia y
   métricas esperadas en `GET /metrics` (`prometheus-client`) y cumplimiento de `set -euo pipefail`
   en todos los scripts de `/scripts`.
5. **Compuerta de Integración Continua (GitHub Actions)**: Ejecución verde y obligatoria de `ruff`,
   `ansible-lint`, `pytest` (con mocks de NetBox/Ansible) y validación de construcción Docker.

## Governance

Esta constitución es la norma arquitectónica suprema de **NetPulse-Provisioner** y prevalece sobre
cualquier especificación, plan técnico, convención informal o código existente.

- **Procedimiento de Enmienda**: Cualquier modificación, adición o excepción a estos principios DEBE
  proponerse formalmente mediante cambio documentado que incluya justificación técnica, análisis de
  impacto sobre especificaciones y planes activos, plan de migración cuando corresponda y aprobación
  explícita antes de su ratificación.
- **Política de Versionado**: Esta constitución sigue versionado semántico (`MAJOR.MINOR.PATCH`):
  - `MAJOR`: Eliminación o redefinición incompatible hacia atrás de principios o reglas de
    gobernanza.
  - `MINOR`: Incorporación de nuevos principios/secciones o expansión sustancial de requisitos
    obligatorios.
  - `PATCH`: Aclaraciones, correcciones editoriales o refinamientos sin impacto normativo.
- **Revisión de Cumplimiento**: Toda fase de especificación, diseño (`/speckit.plan` — *Constitution
  Check*) y revisión de Pull Request DEBE verificar explícitamente el cumplimiento de los cinco
  principios inmutables. Cualquier excepción temporal técnicamente inevitable DEBE justificarse por
  escrito en la sección *Complexity Tracking* del plan correspondiente y contar con aprobación
  explícita.

**Version**: 1.0.0 | **Ratified**: 2026-12-05 | **Last Amended**: 2026-12-05
