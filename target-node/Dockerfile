# Imagen ligera del nodo destino (target-edge-node): Ubuntu 24.04 minimal con SSH,
# iproute2/iptables y Python 3 (requerido por los módulos de Ansible).
# Mínimo privilegio: usuario no-root `netops`, autenticación solo por llave pública y
# sudo restringido a `ip`/`iptables` (ver sudoers-netops). La capability NET_ADMIN se
# concede en docker-compose.yml (nunca `privileged: true`).
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        openssh-server \
        iproute2 \
        iptables \
        sudo \
        python3 \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Usuario de automatización: sin contraseña utilizable ('*' => login por password
# imposible, pero la cuenta NO queda bloqueada y sshd sigue aceptando llaves).
# Se elimina el usuario `ubuntu` por defecto de la imagen base.
RUN (userdel -r ubuntu 2>/dev/null || true) \
    && useradd --create-home --shell /bin/bash --uid 1001 netops \
    && usermod -p '*' netops

# sudoers acotado exclusivamente a ip/iptables (NOPASSWD). Se valida en build.
COPY --chmod=0440 sudoers-netops /etc/sudoers.d/netops
RUN chown root:root /etc/sudoers.d/netops && visudo -cf /etc/sudoers.d/netops

# Endurecimiento de sshd (el drop-in se evalúa antes que sshd_config: primer valor gana).
RUN mkdir -p /run/sshd \
    && printf '%s\n' \
        'PasswordAuthentication no' \
        'KbdInteractiveAuthentication no' \
        'PermitRootLogin no' \
        'PubkeyAuthentication yes' \
        'AuthenticationMethods publickey' \
        'AllowUsers netops' \
        'AllowTcpForwarding no' \
        'X11Forwarding no' \
        'PermitEmptyPasswords no' \
        'MaxAuthTries 3' \
        'LoginGraceTime 20' \
        > /etc/ssh/sshd_config.d/00-netpulse-hardening.conf

COPY --chmod=0755 entrypoint.sh /usr/local/bin/entrypoint.sh

EXPOSE 22

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=5 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/22"]

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
