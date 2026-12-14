"""Contract tests for OpenAPI alignment, Ansible playbook invariants, and Bash scripts."""

from __future__ import annotations

from pathlib import Path

import httpx
import yaml

from app.main import app

REPO_ROOT = Path(__file__).resolve().parents[2]
SPEC_OPENAPI_PATH = (
    REPO_ROOT / "specs" / "001-vlan-self-service-portal" / "contracts" / "openapi.yaml"
)


def test_fastapi_routes_match_full_openapi_contract() -> None:
    contract = yaml.safe_load(SPEC_OPENAPI_PATH.read_text(encoding="utf-8"))
    app_paths = app.openapi()["paths"]

    for path, methods in contract["paths"].items():
        assert path in app_paths, f"Missing OpenAPI path in FastAPI app: {path}"
        for method in methods:
            assert method in app_paths[path], f"Missing method {method.upper()} on {path}"


def test_ansible_inventory_and_playbooks_enforce_idempotency_invariants() -> None:
    hosts = yaml.safe_load((REPO_ROOT / "ansible" / "inventory" / "hosts.yml").read_text("utf-8"))
    edge_hosts = hosts["all"]["children"]["edge_nodes"]["hosts"]
    assert "target-edge-node" in edge_hosts
    assert edge_hosts["target-edge-node"]["ansible_user"] == "netops"
    assert edge_hosts["target-edge-node"]["ansible_become"] is False

    prov = yaml.safe_load(
        (REPO_ROOT / "ansible" / "playbooks" / "provision_vlan.yml").read_text("utf-8")
    )
    assert prov[0]["become"] is False
    assert prov[0]["vars"]["firewall_comment"] == "netpulse-vlan-{{ vlan_id }}"
    prov_tasks = prov[0]["tasks"]
    assert any(
        "/usr/sbin/iptables" in task.get("ansible.builtin.command", {}).get("argv", [])
        for task in prov_tasks
    )
    for task in prov_tasks:
        if "ansible.builtin.command" in task:
            assert "changed_when" in task, f"Missing changed_when on command task: {task['name']}"

    deprov = yaml.safe_load(
        (REPO_ROOT / "ansible" / "playbooks" / "deprovision_vlan.yml").read_text("utf-8")
    )
    assert deprov[0]["become"] is False
    assert deprov[0]["vars"]["firewall_comment"] == "netpulse-vlan-{{ vlan_id }}"
    deprov_tasks = deprov[0]["tasks"]
    iptables_del_tasks = [
        t
        for t in deprov_tasks
        if "/usr/sbin/iptables" in t.get("ansible.builtin.command", {}).get("argv", [])
        and "-D" in t.get("ansible.builtin.command", {}).get("argv", [])
    ]
    assert len(iptables_del_tasks) == 3
    for task in deprov_tasks:
        if "ansible.builtin.command" in task:
            assert "changed_when" in task


def test_operational_scripts_use_defensive_bash_and_lf_endings() -> None:
    scripts_dir = REPO_ROOT / "scripts"
    for name in ("bootstrap_netbox.sh", "healthcheck.sh", "backup_audit.sh"):
        path = scripts_dir / name
        raw = path.read_bytes()
        assert b"\r" not in raw, f"{name} contains CRLF line endings"
        lines = raw.decode("utf-8").splitlines()
        assert lines[0] == "#!/usr/bin/env bash"
        assert "set -euo pipefail" in lines


async def test_frontend_portal_and_openapi_routes_served() -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        index_resp = await client.get("/")
        assert index_resp.status_code == 200
        assert "text/html" in index_resp.headers["content-type"]
        assert "NetPulse-Provisioner" in index_resp.text

        js_resp = await client.get("/static/app.js")
        assert js_resp.status_code == 200
        assert "/api/v1/requests" in js_resp.text

        openapi_resp = await client.get("/openapi.json")
        assert openapi_resp.status_code == 200
