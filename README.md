# NetPulse-Provisioner — Self-Service Network Provisioning & IaC Portal

![Python 3.12](https://img.shields.io/badge/PYTHON_3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI Async](https://img.shields.io/badge/FASTAPI_ASYNC-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/POSTGRESQL_16-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![NetBox v4.1 IPAM](https://img.shields.io/badge/NETBOX_V4.1_IPAM-00A8E8?style=for-the-badge&logo=netbox&logoColor=white)
![Ansible IaC](https://img.shields.io/badge/ANSIBLE_IAC-EE0000?style=for-the-badge&logo=ansible&logoColor=white)
![Zero-Trust RBAC + JWT](https://img.shields.io/badge/ZERO--TRUST_RBAC_%2B_JWT-7C3AED?style=for-the-badge&logo=jsonwebtokens&logoColor=white)
![Prometheus Metrics](https://img.shields.io/badge/PROMETHEUS_METRICS-E6522C?style=for-the-badge&logo=prometheus&logoColor=white)
![Docker Compose 6 Services](https://img.shields.io/badge/DOCKER_COMPOSE_%286_SERVICES%29-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![Pytest 22/22 Passing](https://img.shields.io/badge/PYTEST_22%2F22_PASSING-10B981?style=for-the-badge&logo=pytest&logoColor=white)

**NetPulse-Provisioner** is a containerized, Zero-Trust self-service platform for automated L2/L3 network segment provisioning (**VLANs `100–999`** and **`/24` or `/26` IPv4 subnets** inside `10.50.0.0/16`) backed by **NetBox v4.1** as the IPAM Source of Truth, **FastAPI + PostgreSQL 16** for an audited state machine, and idempotent **Ansible** playbooks executed via `ansible-runner` against a least-privilege Linux edge node (`target-edge-node`).

---

## Executive Summary

Manual VLAN and subnet provisioning via ticketing queues introduces multi-day lead times, spreadsheet IP conflicts, configuration drift, and orphaned resources when partial failures occur. **NetPulse-Provisioner** eliminates those bottlenecks by unifying:

1. **Self-Service with Guardrails**: Developers request isolated `/24` or `/26` segments on demand within configurable active-VLAN quotas and strict RBAC isolation (`developer` vs `sre_admin`).
2. **Source-of-Truth IPAM**: Dynamic allocation against **NetBox v4.1** (`available-vlans` & `available-prefixes`) serialized via PostgreSQL advisory locks (`pg_advisory_xact_lock`).
3. **Idempotent IaC & Compensating Rollback**: Deterministic creation/teardown of `eth0.<vlan_id>`, gateway IPs, and tagged `iptables` rules (`netpulse-vlan-<vlan_id>`), with automatic reverse rollback (`DELETE prefix -> DELETE vlan`) whenever provisioning fails or times out.
4. **Full Auditability & Native Observability**: Append-only transition history in UTC, persisted `ansible-runner` `stdout`/`stderr`, structured JSON logs correlated by `request_id`, and a native Prometheus `/metrics` endpoint.

---

## End-to-End Architecture

```mermaid
flowchart LR
    User["Developer / SRE Admin<br/>Zero-Build Web Portal"] -->|"HTTPS / Bearer JWT<br/>X-Request-ID"| API["FastAPI Backend<br/>PyJWT + RBAC + ContextVar Logs"]
    API -->|"SQLAlchemy Async<br/>pg_advisory_xact_lock"| DB[("PostgreSQL 16<br/>app-db")]
    API -->|"REST API (httpx)<br/>available-vlans / prefixes"| NB["NetBox v4.1<br/>Lightweight Single-Worker"]
    NB --> NBDB[("netbox-db + redis")]
    API -->|"ansible-runner<br/>SSH (ED25519 :ro)"| Edge["target-edge-node<br/>Ubuntu 24.04 + NET_ADMIN<br/>eth0.<vlan_id> + iptables"]
    Prom["Prometheus Scraper"] -->|"GET /metrics"| API
```

### Audited State Machine & Compensating Rollback

```mermaid
stateDiagram-v2
    [*] --> PENDING: POST /api/v1/requests
    PENDING --> VALIDATING: Auto or SRE Approve
    VALIDATING --> PROVISIONING: Quota OK + NetBox VLAN & Prefix Reserved
    VALIDATING --> FAILED: Quota / Pool Exhausted (Rollback VLAN if created)
    PROVISIONING --> COMPLETED: provision_vlan.yml (rc == 0)
    PROVISIONING --> FAILED: rc != 0 or Timeout (Auto Rollback Prefix & VLAN)
    COMPLETED --> DEPROVISIONING: POST /deprovision (sre_admin)
    FAILED --> DEPROVISIONING: Retry (only if failed during DEPROVISIONING)
    DEPROVISIONING --> DEPROVISIONED: deprovision_vlan.yml OK + NetBox Released
    DEPROVISIONING --> FAILED: Edge cleanup or NetBox release failed
```

---

## End-to-End Visual Walkthrough

1. **Self-Service Developer Portal (`dev_alice`)**  
   Zero-build web UI where a developer requests an isolated `/24` subnet (`payments-core`), automatically allocating `VLAN 100` (`10.50.0.0/24`, gateway `10.50.0.1`) via NetBox v4.1 and transitioning to `COMPLETED`.

   ![Self-Service Developer Portal](docs/images/1_portal_developer_request.png)

2. **Live Split-Screen Verification (Control Plane + Linux Edge Node)**  
   Side-by-side proof showing `COMPLETED` requests (`VLAN 100` and `VLAN 101`) in the portal alongside live `802.1Q` subinterfaces (`eth0.100@eth0` `10.50.0.1/24`, `eth0.101@eth0` `10.50.1.1/24`) and tagged `iptables` `FORWARD` rules inside `target-edge-node`.

   ![Live Split-Screen Verification](docs/images/2_split_screen_live_network.png)

3. **Audited State Machine & `ansible-runner` Logs**  
   Detail modal displaying UTC state transitions (`INIT -> PENDING -> VALIDATING -> PROVISIONING -> COMPLETED`), rollback status (`NOT_NEEDED`), and idempotent Ansible playbook execution (`status=successful | rc=0`).

   ![Audited State Machine and Ansible Logs Modal](docs/images/3_ansible_audit_modal.png)

4. **Zero-Trust RBAC (`sre_bob`) & Controlled Decommissioning**  
   Global SRE inventory view (`SRE_ADMIN` role) showing lifecycle decommissioning (`DEPROVISIONED` for `VLAN 101`) with automated cleanup on the Linux target node and IPAM pool release in NetBox.

   ![SRE Admin Controlled Decommissioning](docs/images/4_sre_admin_deprovision.png)

5. **Native Prometheus Observability (`GET /metrics`)**  
   Real-time operational metrics exported via `prometheus-client` (`netpulse_requests_total`, `netpulse_provisioning_duration_seconds`, `netpulse_active_allocations`, and `netpulse_iac_failures_total`).

   ![Prometheus Metrics Endpoint](docs/images/5_prometheus_metrics.png)

---

## Tech Stack & Container Topology

| Component | Technology | Role & Resource Footprint (`mem_limit`) |
|---|---|---|
| **API & Portal** | Python 3.12, FastAPI, Uvicorn, Tailwind CDN + Vanilla JS | Auth/RBAC, state machine, zero-build UI, `/metrics` (`256 MB`) |
| **Application DB** | PostgreSQL 16 (`postgres:16-alpine`) | Users, requests, append-only audit log, Ansible logs (`256 MB`) |
| **IPAM / DCIM SoT** | NetBox `v4.1-3.0.2` (`WORKERS=1`, `HOUSEKEEPING_INTERVAL=0`) | VLAN Group (`100–999`), Parent Prefix (`10.50.0.0/16`) (`640 MB`) |
| **NetBox Backing** | `postgres:16-alpine` + `redis:7-alpine` | Dedicated NetBox persistence & cache (`256 MB` + `96 MB`) |
| **IaC Engine** | `ansible-runner` + `ansible-core` 2.17+ | Executes idempotent `provision_vlan.yml` & `deprovision_vlan.yml` |
| **Target Edge Node** | Ubuntu 24.04 (`openssh-server`, `iproute2`, `iptables`) | Least-privilege `netops` + `cap_add: ["NET_ADMIN"]` (`128 MB`) |

> **Local RAM Efficiency**: Total `mem_limit` ceiling across all 6 containers is **1,632 MB** (~1.0–1.2 GB typical idle RSS), achieved by running NetBox in single-worker synchronous IPAM mode without a separate `netbox-worker` container and serving a zero-build frontend directly from FastAPI.

---

## Security, Idempotency & Observability Guarantees

- **Zero-Trust Security**:
  - Mandatory `PyJWT` (`HS256`) authentication and strict RBAC: `developer` (`dev_alice`) is scoped strictly to own requests; `sre_admin` (`sre_bob`) has global inventory, approval, decommissioning, and audit access.
  - Zero hardcoded secrets in Git (`.env` excluded via `.gitignore`; SSH private keys generated locally in `ansible/ssh/` and mounted `:ro`).
  - `backend` drops all Linux capabilities (`cap_drop: [ALL]`, `no-new-privileges:true`); `target-edge-node` grants only `NET_ADMIN` (never `privileged: true`) with `sudoers` restricted exclusively to `ip` and `iptables` for user `netops`.
- **Idempotency**:
  - `provision_vlan.yml` checks link existence, operational state, and assigned IPv4 before creating `eth0.<vlan_id>`, and applies idempotent `iptables` rules (`-C` check prior to `-A`) tagged `netpulse-vlan-<vlan_id>`.
  - `deprovision_vlan.yml` verifies and removes rules in reverse order (`-C` check prior to `-D`) and deletes `eth0.<vlan_id>` only if present.
- **Observability & SRE Scripts**:
  - Single-line JSON logs with `request_id` (`ContextVar` + `X-Request-ID` header).
  - Native Prometheus endpoint `GET /metrics` exposing `netpulse_requests_total`, `netpulse_provisioning_duration_seconds`, `netpulse_active_allocations`, and `netpulse_iac_failures_total`.
  - Defensive Bash scripts (`set -euo pipefail`) in `scripts/`: `bootstrap_netbox.sh`, `healthcheck.sh`, and `backup_audit.sh` (`pg_dump` gzip with 7-backup rotation).

---

## Quickstart (Local Containerized Stack)

### 1. Configure Environment & Ephemeral SSH Keys

```bash
cp .env.example .env
# Edit .env and replace all "change_me_*" placeholders with local secrets:
#   NETBOX_API_TOKEN (40 chars), JWT_SECRET_KEY (>=32 chars), DB & seed passwords

ssh-keygen -t ed25519 -N "" -C "netpulse-ansible" -f ansible/ssh/id_ed25519
chmod 600 ansible/ssh/id_ed25519
```

### 2. Start the Stack, Run Migrations & Bootstrap NetBox

```bash
docker compose up -d --build
docker compose exec backend alembic upgrade head
bash scripts/bootstrap_netbox.sh
bash scripts/healthcheck.sh
```

Access the portal at **`http://localhost:8000`** (OpenAPI docs at `http://localhost:8000/docs`, Prometheus metrics at `http://localhost:8000/metrics`, NetBox UI at `http://localhost:8080`).

### 3. Local CI Quality Checks

```bash
ruff check backend tests --config backend/pyproject.toml
ruff format --check backend tests --config backend/pyproject.toml
ansible-lint ansible/playbooks/*.yml
(cd backend && pytest -v)
docker compose --env-file .env.example config --quiet
```

---

## 60-Second Split-Screen Live Demo Script

Designed for recording a crisp 60-second SRE portfolio walkthrough (`1920x1080` split screen):

- **Left Pane (Browser)**: Open `http://localhost:8000`
- **Right Pane (Terminal)**: Attach a live 1-second network watch inside `target-edge-node`:

```bash
# Identify or set container name, or use docker compose exec directly:
docker exec -it netpulse-target-edge-node watch -n 1 "ip -br addr && echo '---' && sudo iptables -L FORWARD -n -v"
# (Alternative with Compose service name):
# docker compose exec target-edge-node watch -n 1 "ip -br addr && echo '---' && sudo iptables -L FORWARD -n -v"
```

| Time | Left Pane (Web Portal) | Right Pane (`target-edge-node` Watch) | Narration / Takeaway |
|---|---|---|---|
| **0:00 – 0:10** | Click **`dev_alice`** quick-fill, enter password, and sign in. Show the empty/scoped developer view and RBAC badge. | Shows only baseline `lo` and `eth0` interfaces; zero `netpulse-vlan-*` rules in `FORWARD`. | Zero-Trust JWT login scoped to the `developer` role. |
| **0:10 – 0:25** | Submit form: `tenant=payments`, `environment=dev`, `subnet_size=/24`, `description="Checkout API"`. | Row transitions `PENDING -> VALIDATING -> PROVISIONING`. | NetBox v4.1 atomically reserves VLAN `100` & `10.50.0.0/24`. |
| **0:25 – 0:35** | Status turns **`COMPLETED`** (`eth0.100`, `10.50.0.1`). Click **Ver Logs Ansible** to inspect `stdout` + UTC audit trail. | **`eth0.100@eth0 UP 10.50.0.1/24`** and `netpulse-vlan-100` `iptables` rules appear live! | Sub-30s self-service delivery verified at the Linux kernel level. |
| **0:35 – 0:50** | Log out, sign in as **`sre_bob`** (`sre_admin`). Point out **Auditoría Global SRE**, click **Desaprovisionar** on VLAN `100`, and confirm. | Status moves `DEPROVISIONING -> DEPROVISIONED`; `eth0.100` and `iptables` rules vanish cleanly. | Controlled decommissioning cleans the edge node before freeing NetBox IPAM. |
| **0:50 – 1:00** | Switch tab/curl `http://localhost:8000/metrics` showing `netpulse_requests_total` & `netpulse_provisioning_duration_seconds`. | Terminal remains clean (`lo`, `eth0` only). | Full-stack observability, zero drift, zero orphaned IPs. |
