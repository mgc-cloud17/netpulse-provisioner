#!/usr/bin/env bash
# healthcheck.sh — verifica la salud de la pila NetPulse-Provisioner.
#
# Comprobaciones (cada una se puede omitir con HEALTHCHECK_SKIP="nombre1,nombre2"):
#   app-db           contenedor healthy + pg_isready dentro de app-db
#   netbox-db        contenedor healthy
#   netbox-redis     contenedor healthy
#   netbox           contenedor healthy + GET {NETBOX_URL}/api/status/ == 200
#   backend          GET {BACKEND_URL}/api/v1/health == 200
#   backend-metrics  GET {BACKEND_URL}/metrics == 200
#   ssh              login por llave como netops@target-edge-node (desde una imagen
#                    backend efímera en la red de Compose) y sudo -n ip / iptables
#
# Uso:     bash scripts/healthcheck.sh [-h|--help]
# Ejemplo: HEALTHCHECK_SKIP="backend,backend-metrics" bash scripts/healthcheck.sh
#          (útil en el Hito 1, cuando el backend aún no está implementado)
# Config:  variables de entorno o .env (ver .env.example).
# Códigos de salida: 0 todo OK | 1 al menos una comprobación falló | 2 error de uso.
set -euo pipefail
IFS=$'\n\t'

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

log() {
    local IFS=' '
    printf '%s [%s] healthcheck: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "${*:2}" >&2
}

usage_error() {
    log ERROR "$*"
    exit 2
}

usage() {
    sed -n '2,18p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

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
# Presentación de resultados
# ---------------------------------------------------------------------------
declare -i checks_total=0 checks_failed=0 checks_skipped=0

report() { # report ESTADO NOMBRE DETALLE
    printf '[%-4s] %-16s %s\n' "$1" "$2" "$3"
}

pass() {
    checks_total+=1
    report " OK " "$1" "$2"
}

fail() {
    checks_total+=1
    checks_failed+=1
    report "FAIL" "$1" "$2"
}

is_skipped() {
    local skip=",${HEALTHCHECK_SKIP// /},"
    [[ "${skip}" == *",$1,"* ]]
}

# ---------------------------------------------------------------------------
# Comprobaciones
# ---------------------------------------------------------------------------
# container_health SERVICIO -> imprime healthy|unhealthy|starting|running|exited|missing
container_health() {
    local service="$1" cid
    cid="$(docker compose ps --all --quiet "${service}" 2> /dev/null | head -n 1 || true)"
    if [[ -z "${cid}" ]]; then
        printf 'missing'
        return 0
    fi
    docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' \
        "${cid}" 2> /dev/null || printf 'missing'
}

# http_status URL [con_token]  -> imprime el código HTTP (000 si no hay conexión)
http_status() {
    local url="$1" with_token="${2:-}" code
    if [[ -n "${with_token}" && -n "${NETBOX_API_TOKEN:-}" ]]; then
        code="$(printf 'header = "Authorization: Token %s"\n' "${NETBOX_API_TOKEN}" \
            | curl --silent --output /dev/null --write-out '%{http_code}' --max-time 5 \
                --header 'Accept: application/json' --config - "${url}" 2> /dev/null)" || true
    else
        code="$(curl --silent --output /dev/null --write-out '%{http_code}' --max-time 5 \
            --header 'Accept: application/json' "${url}" 2> /dev/null)" || true
    fi
    printf '%s' "${code:-000}"
}

check_container() { # check_container NOMBRE_CHECK SERVICIO
    local name="$1" service="$2" state
    if is_skipped "${name}"; then
        checks_skipped+=1
        report SKIP "${name}" "omitido (HEALTHCHECK_SKIP)"
        return 0
    fi
    state="$(container_health "${service}")"
    if [[ "${state}" == "healthy" ]]; then
        pass "${name}" "contenedor healthy"
    else
        fail "${name}" "contenedor en estado '${state}' (esperado: healthy)"
    fi
    return 0
}

check_app_db() {
    local out
    if is_skipped app-db; then
        checks_skipped+=1
        report SKIP app-db "omitido (HEALTHCHECK_SKIP)"
        return 0
    fi
    if out="$(docker compose exec -T app-db sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' 2>&1)"; then
        pass app-db "$(container_health app-db); pg_isready: ${out}"
    else
        fail app-db "pg_isready falló (contenedor: $(container_health app-db)): ${out:0:200}"
    fi
    return 0
}

check_netbox() {
    local code state
    if is_skipped netbox; then
        checks_skipped+=1
        report SKIP netbox "omitido (HEALTHCHECK_SKIP)"
        return 0
    fi
    state="$(container_health netbox)"
    code="$(http_status "${NETBOX_URL}/api/status/" with_token)"
    if [[ "${state}" == "healthy" && "${code}" == "200" ]]; then
        pass netbox "contenedor healthy; GET /api/status/ -> HTTP ${code}"
    else
        fail netbox "contenedor '${state}'; GET ${NETBOX_URL}/api/status/ -> HTTP ${code}"
    fi
    return 0
}

check_http() { # check_http NOMBRE URL
    local name="$1" url="$2" code
    if is_skipped "${name}"; then
        checks_skipped+=1
        report SKIP "${name}" "omitido (HEALTHCHECK_SKIP)"
        return 0
    fi
    code="$(http_status "${url}")"
    if [[ "${code}" == "200" ]]; then
        pass "${name}" "GET ${url} -> HTTP ${code}"
    else
        fail "${name}" "GET ${url} -> HTTP ${code}"
    fi
    return 0
}

check_ssh() {
    local out key_path="${ANSIBLE_SSH_KEY_PATH:-/app/ansible/ssh/id_ed25519}"
    local user="${TARGET_NODE_USER:-netops}" host="${TARGET_NODE_HOST:-target-edge-node}"
    if is_skipped ssh; then
        checks_skipped+=1
        report SKIP ssh "omitido (HEALTHCHECK_SKIP)"
        return 0
    fi
    # Contenedor efímero basado en la imagen backend (incluye openssh-client y monta
    # ./ansible:ro): prueba el mismo camino que usará ansible-runner.
    if out="$(timeout 90 docker compose run --rm --no-deps -T --entrypoint ssh backend \
        -i "${key_path}" -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=no \
        -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR "${user}@${host}" \
        'echo "usuario=$(id -un)" && sudo -n ip -V && sudo -n iptables -V' 2>&1)"; then
        pass ssh "${user}@${host}: llave OK; sudo ip/iptables OK ($(tr '\n' ' ' <<< "${out}" | cut -c1-110))"
    else
        fail ssh "${user}@${host} inaccesible o sudo restringido incorrecto: ${out:0:200}"
    fi
    return 0
}

# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------
case "${1:-}" in
    -h | --help)
        usage
        exit 0
        ;;
    '') ;;
    *) usage_error "Argumento no reconocido: '$1' (use --help)." ;;
esac

for dep in docker curl timeout; do
    command -v "${dep}" > /dev/null 2>&1 || usage_error "Dependencia requerida no encontrada: ${dep}"
done

cd "${REPO_ROOT}"
load_env_file "${REPO_ROOT}/.env"

NETBOX_URL="${NETBOX_URL:-http://localhost:8080}"
NETBOX_URL="${NETBOX_URL%/}"
BACKEND_URL="${BACKEND_URL:-http://localhost:8000}"
BACKEND_URL="${BACKEND_URL%/}"
HEALTHCHECK_SKIP="${HEALTHCHECK_SKIP:-}"

printf '== NetPulse-Provisioner healthcheck (%s) ==\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"

check_app_db
check_container netbox-db netbox-db
check_container netbox-redis netbox-redis
check_netbox
check_http backend "${BACKEND_URL}/api/v1/health"
check_http backend-metrics "${BACKEND_URL}/metrics"
check_ssh

printf -- '-- resumen: %d verificadas, %d fallidas, %d omitidas --\n' \
    "${checks_total}" "${checks_failed}" "${checks_skipped}"

if ((checks_failed > 0)); then
    exit 1
fi
