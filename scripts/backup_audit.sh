#!/usr/bin/env bash
# backup_audit.sh — respaldo comprimido de app-db (auditoría, solicitudes y usuarios).
#
# Ejecuta `pg_dump` dentro del contenedor app-db, comprime con gzip y guarda
#   {BACKUP_DIR}/app-db_{POSTGRES_DB}_{YYYYMMDDTHHMMSSZ}.sql.gz   (hora UTC)
# Valida la integridad del archivo y aplica rotación: conserva únicamente los
# últimos BACKUP_RETENTION_COUNT respaldos (7 por defecto) que sigan el patrón
# `app-db_*.sql.gz` dentro de BACKUP_DIR; ningún otro archivo se toca.
#
# Uso:    bash scripts/backup_audit.sh [-h|--help]
# Config: BACKUP_DIR (relativo a la raíz del repo; por defecto "backups"),
#         BACKUP_RETENTION_COUNT (entero >= 1; por defecto 7). Ver .env.example.
# Salida: ruta del respaldo creado en stdout; logs en stderr.
# Códigos de salida: 0 éxito | 1 fallo en ejecución | 2 error de uso/configuración.
set -euo pipefail
IFS=$'\n\t'
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
tmp_file=""

log() {
    local IFS=' '
    printf '%s [%s] backup_audit: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "${*:2}" >&2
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
    sed -n '2,14p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

cleanup() {
    if [[ -n "${tmp_file}" ]]; then
        rm -f -- "${tmp_file}"
    fi
}
trap cleanup EXIT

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

for dep in docker gzip; do
    command -v "${dep}" > /dev/null 2>&1 || usage_error "Dependencia requerida no encontrada: ${dep}"
done

cd "${REPO_ROOT}"
load_env_file "${REPO_ROOT}/.env"

BACKUP_DIR="${BACKUP_DIR:-backups}"
BACKUP_RETENTION_COUNT="${BACKUP_RETENTION_COUNT:-7}"
[[ "${BACKUP_RETENTION_COUNT}" =~ ^[0-9]+$ ]] && ((BACKUP_RETENTION_COUNT >= 1)) \
    || usage_error "BACKUP_RETENTION_COUNT debe ser un entero >= 1 (valor: '${BACKUP_RETENTION_COUNT}')."
[[ -n "${POSTGRES_DB:-}" && "${POSTGRES_DB}" =~ ^[A-Za-z0-9_-]+$ ]] \
    || usage_error "POSTGRES_DB no está definido o contiene caracteres no permitidos (revisa .env)."
if [[ "${BACKUP_DIR}" != /* ]]; then
    BACKUP_DIR="${REPO_ROOT}/${BACKUP_DIR}"
fi

# ---------------------------------------------------------------------------
# Respaldo
# ---------------------------------------------------------------------------
running_services="$(docker compose ps --status running --services 2> /dev/null || true)"
if ! grep -qx 'app-db' <<< "${running_services}"; then
    die "El servicio app-db no está en ejecución (docker compose up -d app-db)."
fi

mkdir -p -- "${BACKUP_DIR}"
timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
final_file="${BACKUP_DIR}/app-db_${POSTGRES_DB}_${timestamp}.sql.gz"
tmp_file="$(mktemp "${BACKUP_DIR}/.app-db_dump.XXXXXX")"

log INFO "Ejecutando pg_dump de '${POSTGRES_DB}' (UTC ${timestamp})..."
if ! docker compose exec -T app-db \
    sh -c 'exec pg_dump --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --no-owner --format=plain' \
    | gzip -9 > "${tmp_file}"; then
    die "pg_dump falló; no se generó respaldo."
fi

# Validación: integridad gzip, tamaño > 0 y cabecera típica de pg_dump.
gzip -t -- "${tmp_file}" || die "El respaldo generado está corrupto (gzip -t)."
[[ -s "${tmp_file}" ]] || die "El respaldo generado está vacío."
first_line=""
IFS= read -r first_line < <(gzip -dc -- "${tmp_file}" 2> /dev/null) || true
[[ "${first_line}" == *PostgreSQL* ]] || die "El respaldo no parece un volcado de PostgreSQL (primera línea: '${first_line:0:80}')."

mv -- "${tmp_file}" "${final_file}"
tmp_file=""
chmod 600 -- "${final_file}"
log INFO "Respaldo creado: ${final_file} ($(wc -c < "${final_file}") bytes)."

# ---------------------------------------------------------------------------
# Rotación: conservar los N más recientes (los nombres ordenan por fecha UTC).
# ---------------------------------------------------------------------------
mapfile -t backups < <(find "${BACKUP_DIR}" -maxdepth 1 -type f -name 'app-db_*.sql.gz' -print | LC_ALL=C sort -r)
if ((${#backups[@]} > BACKUP_RETENTION_COUNT)); then
    for old in "${backups[@]:BACKUP_RETENTION_COUNT}"; do
        rm -f -- "${old}"
        log INFO "Rotación: eliminado respaldo antiguo ${old##*/}"
    done
fi
log INFO "Respaldos conservados: $((${#backups[@]} > BACKUP_RETENTION_COUNT ? BACKUP_RETENTION_COUNT : ${#backups[@]})) (retención=${BACKUP_RETENTION_COUNT})."

printf '%s\n' "${final_file}"
