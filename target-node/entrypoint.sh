#!/usr/bin/env bash
# entrypoint.sh — arranque seguro de target-edge-node.
#   1. Instala la llave pública montada (solo lectura) como authorized_keys de `netops`
#      con permisos 700 (~/.ssh) y 600 (authorized_keys).
#   2. Genera las host keys de sshd si no existen.
#   3. Ejecuta sshd en primer plano (PID 1 vía exec) registrando en stderr.
set -euo pipefail

readonly NETOPS_USER="netops"
readonly NETOPS_HOME="/home/${NETOPS_USER}"
readonly PUBKEY_SRC="${NETOPS_AUTHORIZED_KEY_FILE:-/run/netpulse/netops_authorized_key.pub}"

log() { printf '[target-edge-node] %s\n' "$*" >&2; }

if [[ ! -f "${PUBKEY_SRC}" ]]; then
    log "ERROR: no se encontró la llave pública en '${PUBKEY_SRC}'."
    log "       Genérala en el host antes de levantar la pila:"
    log "       ssh-keygen -t ed25519 -N \"\" -C netpulse-ansible -f ansible/ssh/id_ed25519"
    exit 1
fi

if ! ssh-keygen -l -f "${PUBKEY_SRC}" > /dev/null 2>&1; then
    log "ERROR: '${PUBKEY_SRC}' no es una llave pública SSH válida."
    exit 1
fi

install -d -m 700 -o "${NETOPS_USER}" -g "${NETOPS_USER}" "${NETOPS_HOME}/.ssh"
install -m 600 -o "${NETOPS_USER}" -g "${NETOPS_USER}" "${PUBKEY_SRC}" "${NETOPS_HOME}/.ssh/authorized_keys"
log "authorized_keys instalado para '${NETOPS_USER}' ($(ssh-keygen -l -f "${NETOPS_HOME}/.ssh/authorized_keys" | cut -d' ' -f2))."

ssh-keygen -A > /dev/null
mkdir -p /run/sshd

log "iniciando sshd (solo autenticación por llave pública)."
exec /usr/sbin/sshd -D -e
