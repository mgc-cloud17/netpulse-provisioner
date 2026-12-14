#!/usr/bin/env bash
# bootstrap_netbox.sh — inicializa NetBox v4.1 como fuente de verdad (idempotente).
#
# Espera a que NetBox responda en /api/status/ y garantiza, vía API REST, la
# existencia de:
#   * Site        dc-edge-01                (NETBOX_SITE_SLUG)
#   * VLAN Group  netpulse-vlans            (NETBOX_VLAN_GROUP_SLUG) con
#                 vid_ranges [[100, 999]]   (NetBox >= 4.1 ya no usa min_vid/max_vid)
#   * Prefijo     10.50.0.0/16 (container)  (NETBOX_PARENT_PREFIX)
#
# Ejecutarlo varias veces converge al mismo estado sin duplicar objetos.
#
# Uso:    bash scripts/bootstrap_netbox.sh [-h|--help]
# Config: variables de entorno o archivo .env en la raíz (ver .env.example):
#         NETBOX_URL, NETBOX_API_TOKEN (obligatoria), NETBOX_SITE_*, NETBOX_VLAN_GROUP_*,
#         NETBOX_PARENT_PREFIX, NETBOX_WAIT_TIMEOUT.
# Salida: logs en stderr; resumen JSON con los IDs de NetBox en stdout.
# Códigos de salida: 0 éxito | 1 fallo en ejecución | 2 error de uso/configuración.
set -euo pipefail
IFS=$'\n\t'

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
log() {
    local IFS=' ' level="$1"
    shift
    printf '%s [%s] bootstrap_netbox: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${level}" "$*" >&2
}

die() {
    log ERROR "$*"
    exit 1
}

usage_error() {
    log ERROR "$*"
    exit 2
}

usage() {
    sed -n '2,18p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

# Carga KEY=VALUE de un .env sin ejecutar su contenido; las variables ya presentes
# en el entorno tienen prioridad.
load_env_file() {
    local file="$1" line key value
    if [[ ! -f "${file}" ]]; then
        return 0
    fi
    while IFS= read -r line || [[ -n "${line}" ]]; do
        line="${line%$'\r'}"
        if [[ "${line}" =~ ^[[:space:]]*(#|$) ]]; then
            continue
        fi
        if [[ "${line}" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
            key="${BASH_REMATCH[1]}"
            value="${BASH_REMATCH[2]}"
            if [[ "${value}" =~ ^\"(.*)\"$ ]] || [[ "${value}" =~ ^\'(.*)\'$ ]]; then
                value="${BASH_REMATCH[1]}"
            fi
            if [[ -z "${!key+x}" ]]; then
                export "${key}=${value}"
            fi
        fi
    done < "${file}"
    return 0
}

# ---------------------------------------------------------------------------
# Cliente HTTP mínimo para NetBox
#   nb_request MÉTODO RUTA [JSON]  ->  deja HTTP_STATUS y HTTP_BODY
# El token viaja por stdin (--config -) para no exponerlo en la lista de procesos.
# ---------------------------------------------------------------------------
HTTP_STATUS=""
HTTP_BODY=""

nb_request() {
    local method="$1" path="$2" payload="${3:-}" tmp
    local -a args
    tmp="$(mktemp)"
    args=(--silent --show-error --output "${tmp}" --write-out '%{http_code}'
        --connect-timeout 5 --max-time 30 --request "${method}"
        --header 'Accept: application/json' --header 'Content-Type: application/json'
        --config -)
    if [[ -n "${payload}" ]]; then
        args+=(--data "${payload}")
    fi
    HTTP_STATUS="$(printf 'header = "Authorization: Token %s"\n' "${NETBOX_API_TOKEN}" \
        | curl "${args[@]}" "${NETBOX_URL}${path}" 2> /dev/null)" || true
    HTTP_STATUS="${HTTP_STATUS:-000}"
    HTTP_BODY="$(cat "${tmp}")"
    rm -f -- "${tmp}"
    return 0
}

expect_status() {
    local want="$1" what="$2"
    if [[ "${HTTP_STATUS}" != "${want}" ]]; then
        if [[ "${HTTP_STATUS}" == "403" || "${HTTP_STATUS}" == "401" ]]; then
            log ERROR "Token rechazado por NetBox: verifica que NETBOX_API_TOKEN coincida con SUPERUSER_API_TOKEN."
        fi
        die "${what}: HTTP ${HTTP_STATUS} (esperado ${want}). Respuesta: ${HTTP_BODY:0:500}"
    fi
}

# json_field NOMBRE_VAR FILTRO_JQ  — extrae un valor de HTTP_BODY sin subshell, de modo que
# `die` aborte el script incluso dentro de contextos donde `set -e` está desactivado.
json_field() {
    local __out
    if ! __out="$(jq -ec "$2" <<< "${HTTP_BODY}" 2> /dev/null)"; then
        die "Respuesta de NetBox no es JSON válido o carece de '$2': ${HTTP_BODY:0:300}"
    fi
    printf -v "$1" '%s' "${__out}"
}

wait_for_netbox() {
    local deadline=$((SECONDS + NETBOX_WAIT_TIMEOUT)) next_report=$((SECONDS + 15))
    log INFO "Esperando a NetBox en ${NETBOX_URL}/api/status/ (timeout ${NETBOX_WAIT_TIMEOUT}s)..."
    while true; do
        nb_request GET /api/status/
        if [[ "${HTTP_STATUS}" == "200" ]]; then
            log INFO "NetBox disponible (HTTP 200)."
            return 0
        fi
        if ((SECONDS >= deadline)); then
            die "NetBox no respondió HTTP 200 en ${NETBOX_WAIT_TIMEOUT}s (último estado: ${HTTP_STATUS})."
        fi
        if ((SECONDS >= next_report)); then
            log INFO "NetBox aún no está listo (HTTP ${HTTP_STATUS}); reintentando..."
            next_report=$((SECONDS + 15))
        fi
        sleep 5
    done
}

# ensure_resource ETIQUETA RUTA_CONSULTA RUTA_CREACION JSON_CREACION
#   Si existe exactamente 1 coincidencia no hace nada; si no existe, la crea (201).
#   Resultado: RESOURCE_ID (id numérico) y RESOURCE_JSON (objeto devuelto por NetBox).
RESOURCE_ID=""
RESOURCE_JSON=""

lookup_resource() {
    # Devuelve 0 si encontró exactamente un objeto (y lo deja en RESOURCE_*), 1 si no hay ninguno.
    local label="$1" lookup="$2" count
    nb_request GET "${lookup}"
    expect_status 200 "consultar ${label}"
    json_field count '.count'
    if ((count > 1)); then
        die "${label}: ${count} coincidencias para '${lookup}'; resuelve la ambigüedad manualmente."
    fi
    if ((count == 0)); then
        return 1
    fi
    json_field RESOURCE_JSON '.results[0]'
    json_field RESOURCE_ID '.results[0].id'
    return 0
}

ensure_resource() {
    local label="$1" lookup="$2" create_path="$3" payload="$4"
    if lookup_resource "${label}" "${lookup}"; then
        log INFO "${label}: ya existe (id=${RESOURCE_ID}); sin cambios."
        return 0
    fi
    nb_request POST "${create_path}" "${payload}"
    if [[ "${HTTP_STATUS}" == "201" ]]; then
        json_field RESOURCE_JSON '.'
        json_field RESOURCE_ID '.id'
        log INFO "${label}: creado (id=${RESOURCE_ID})."
        return 0
    fi
    # Carrera con otra ejecución concurrente: reintentar la consulta una vez.
    if [[ "${HTTP_STATUS}" == "400" ]] && lookup_resource "${label}" "${lookup}"; then
        log INFO "${label}: creado concurrentemente (id=${RESOURCE_ID}); sin cambios."
        return 0
    fi
    die "crear ${label}: HTTP ${HTTP_STATUS}. Respuesta: ${HTTP_BODY:0:500}"
}

# ---------------------------------------------------------------------------
# Argumentos y configuración
# ---------------------------------------------------------------------------
case "${1:-}" in
    -h | --help)
        usage
        exit 0
        ;;
    '') ;;
    *) usage_error "Argumento no reconocido: '$1' (use --help)." ;;
esac

for dep in curl jq; do
    command -v "${dep}" > /dev/null 2>&1 || usage_error "Dependencia requerida no encontrada: ${dep}"
done

load_env_file "${REPO_ROOT}/.env"

NETBOX_URL="${NETBOX_URL:-http://localhost:8080}"
NETBOX_URL="${NETBOX_URL%/}"
NETBOX_API_TOKEN="${NETBOX_API_TOKEN:-}"
NETBOX_SITE_NAME="${NETBOX_SITE_NAME:-DC Edge 01}"
NETBOX_SITE_SLUG="${NETBOX_SITE_SLUG:-dc-edge-01}"
NETBOX_VLAN_GROUP_NAME="${NETBOX_VLAN_GROUP_NAME:-NetPulse Edge VLANs}"
NETBOX_VLAN_GROUP_SLUG="${NETBOX_VLAN_GROUP_SLUG:-netpulse-vlans}"
NETBOX_PARENT_PREFIX="${NETBOX_PARENT_PREFIX:-10.50.0.0/16}"
NETBOX_WAIT_TIMEOUT="${NETBOX_WAIT_TIMEOUT:-600}"

[[ -n "${NETBOX_API_TOKEN}" ]] || usage_error "NETBOX_API_TOKEN no está definido (revisa .env)."
[[ "${NETBOX_API_TOKEN}" =~ ^[A-Za-z0-9_-]{40}$ ]] \
    || usage_error "NETBOX_API_TOKEN debe tener exactamente 40 caracteres [A-Za-z0-9_-] (openssl rand -hex 20)."
[[ "${NETBOX_WAIT_TIMEOUT}" =~ ^[0-9]+$ ]] || usage_error "NETBOX_WAIT_TIMEOUT debe ser un entero (segundos)."
[[ "${NETBOX_SITE_SLUG}" =~ ^[a-z0-9_-]+$ ]] || usage_error "NETBOX_SITE_SLUG inválido: '${NETBOX_SITE_SLUG}'."
[[ "${NETBOX_VLAN_GROUP_SLUG}" =~ ^[a-z0-9_-]+$ ]] || usage_error "NETBOX_VLAN_GROUP_SLUG inválido: '${NETBOX_VLAN_GROUP_SLUG}'."
[[ "${NETBOX_PARENT_PREFIX}" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}$ ]] \
    || usage_error "NETBOX_PARENT_PREFIX debe ser un CIDR IPv4 (p. ej. 10.50.0.0/16): '${NETBOX_PARENT_PREFIX}'."

# ---------------------------------------------------------------------------
# Ejecución
# ---------------------------------------------------------------------------
wait_for_netbox

# 1) Site
site_payload="$(jq -cn --arg name "${NETBOX_SITE_NAME}" --arg slug "${NETBOX_SITE_SLUG}" \
    '{name: $name, slug: $slug, status: "active", description: "Sitio de borde gestionado por NetPulse-Provisioner"}')"
ensure_resource "Site '${NETBOX_SITE_SLUG}'" \
    "/api/dcim/sites/?slug=${NETBOX_SITE_SLUG}" /api/dcim/sites/ "${site_payload}"
site_id="${RESOURCE_ID}"

# 2) VLAN Group con vid_ranges [[100, 999]]
vlan_group_payload="$(jq -cn --arg name "${NETBOX_VLAN_GROUP_NAME}" --arg slug "${NETBOX_VLAN_GROUP_SLUG}" \
    '{name: $name, slug: $slug, vid_ranges: [[100, 999]], description: "Rango 100-999 gestionado por NetPulse-Provisioner"}')"
ensure_resource "VLAN Group '${NETBOX_VLAN_GROUP_SLUG}'" \
    "/api/ipam/vlan-groups/?slug=${NETBOX_VLAN_GROUP_SLUG}" /api/ipam/vlan-groups/ "${vlan_group_payload}"
vlan_group_id="${RESOURCE_ID}"

# NetBox puede serializar el límite superior de forma inclusiva (999) o canónica (1000).
if ! jq -e '.vid_ranges | length == 1 and .[0][0] == 100 and (.[0][1] == 999 or .[0][1] == 1000)' \
    <<< "${RESOURCE_JSON}" > /dev/null 2>&1; then
    die "El VLAN Group '${NETBOX_VLAN_GROUP_SLUG}' existe con un rango distinto a [[100, 999]]: $(jq -c '.vid_ranges' <<< "${RESOURCE_JSON}"). Corrígelo en NetBox antes de continuar."
fi

# 3) Prefijo padre (contenedor) 10.50.0.0/16 en la tabla global (sin VRF)
prefix_payload="$(jq -cn --arg prefix "${NETBOX_PARENT_PREFIX}" \
    '{prefix: $prefix, status: "container", description: "Bloque padre de NetPulse Self-Service"}')"
ensure_resource "Prefijo padre '${NETBOX_PARENT_PREFIX}'" \
    "/api/ipam/prefixes/?prefix=${NETBOX_PARENT_PREFIX}&vrf_id=null" /api/ipam/prefixes/ "${prefix_payload}"
prefix_id="${RESOURCE_ID}"

log INFO "Bootstrap de NetBox completado."
jq -n --argjson site "${site_id}" --argjson vlan_group "${vlan_group_id}" --argjson prefix "${prefix_id}" \
    '{site_id: $site, vlan_group_id: $vlan_group, parent_prefix_id: $prefix}'
