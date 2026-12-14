"""Integration tests for Prometheus /metrics and structured JSON request_id logging."""

from __future__ import annotations

import json
import logging
from unittest.mock import AsyncMock

import httpx
import respx

from app.core.logging import JsonLogFormatter, reset_request_id, set_request_id
from tests.conftest import make_ansible_result


async def test_prometheus_metrics_endpoint_and_instrumentation(
    app_client: httpx.AsyncClient,
    alice_headers: dict[str, str],
    bob_headers: dict[str, str],
    mock_ansible_service: AsyncMock,
) -> None:
    initial = await app_client.get("/metrics")
    assert initial.status_code == 200
    assert "text/plain" in initial.headers["content-type"]
    assert "netpulse_requests_total" in initial.text
    assert "netpulse_provisioning_duration_seconds" in initial.text
    assert "netpulse_active_allocations" in initial.text
    assert "netpulse_iac_failures_total" in initial.text

    # Successful provisioning increments COMPLETED counter and sets active allocations to 1.0
    with respx.mock(assert_all_called=True) as mock_nb:
        mock_nb.get("http://netbox-test:8080/api/ipam/vlan-groups/?slug=netpulse-vlans").mock(
            return_value=httpx.Response(200, json={"count": 1, "results": [{"id": 10}]})
        )
        mock_nb.post("http://netbox-test:8080/api/ipam/vlan-groups/10/available-vlans/").mock(
            return_value=httpx.Response(201, json={"id": 401, "vid": 160, "name": "np-obs"})
        )
        mock_nb.get("http://netbox-test:8080/api/ipam/prefixes/?prefix=10.50.0.0/16").mock(
            return_value=httpx.Response(200, json={"count": 1, "results": [{"id": 20}]})
        )
        mock_nb.post("http://netbox-test:8080/api/ipam/prefixes/20/available-prefixes/").mock(
            return_value=httpx.Response(201, json={"id": 501, "prefix": "10.50.10.0/24"})
        )

        create_resp = await app_client.post(
            "/api/v1/requests",
            headers=alice_headers,
            json={
                "tenant": "obs",
                "environment": "dev",
                "description": "Observability metric validation",
                "subnet_size": 24,
            },
        )
        assert create_resp.status_code == 202
        req_id = create_resp.json()["request_id"]

    after_prov = await app_client.get("/metrics")
    assert after_prov.status_code == 200
    assert "netpulse_active_allocations 1.0" in after_prov.text
    assert 'final_status="COMPLETED"' in after_prov.text
    assert 'operation="provision",outcome="success"' in after_prov.text

    # Deprovision drops netpulse_active_allocations back to 0.0
    with respx.mock(assert_all_called=True) as mock_nb:
        mock_nb.delete("http://netbox-test:8080/api/ipam/prefixes/501/").mock(
            return_value=httpx.Response(204)
        )
        mock_nb.delete("http://netbox-test:8080/api/ipam/vlans/401/").mock(
            return_value=httpx.Response(204)
        )
        deprov_resp = await app_client.post(
            f"/api/v1/requests/{req_id}/deprovision",
            headers=bob_headers,
        )
        assert deprov_resp.status_code == 202

    after_deprov = await app_client.get("/metrics")
    assert after_deprov.status_code == 200
    assert "netpulse_active_allocations 0.0" in after_deprov.text
    assert 'final_status="DEPROVISIONED"' in after_deprov.text

    # Ansible failure + rollback failure increments stage="ansible" and stage="rollback"
    mock_ansible_service.run_provision_vlan.return_value = make_ansible_result(
        operation_type="provision",
        playbook_name="provision_vlan.yml",
        runner_status="failed",
        return_code=2,
        stdout="",
        stderr="Simulated edge failure",
    )
    with respx.mock(assert_all_called=True) as mock_nb:
        mock_nb.get("http://netbox-test:8080/api/ipam/vlan-groups/?slug=netpulse-vlans").mock(
            return_value=httpx.Response(200, json={"count": 1, "results": [{"id": 10}]})
        )
        mock_nb.post("http://netbox-test:8080/api/ipam/vlan-groups/10/available-vlans/").mock(
            return_value=httpx.Response(201, json={"id": 402, "vid": 161, "name": "np-obs-fail"})
        )
        mock_nb.get("http://netbox-test:8080/api/ipam/prefixes/?prefix=10.50.0.0/16").mock(
            return_value=httpx.Response(200, json={"count": 1, "results": [{"id": 20}]})
        )
        mock_nb.post("http://netbox-test:8080/api/ipam/prefixes/20/available-prefixes/").mock(
            return_value=httpx.Response(201, json={"id": 502, "prefix": "10.50.11.0/26"})
        )
        mock_nb.delete("http://netbox-test:8080/api/ipam/prefixes/502/").mock(
            return_value=httpx.Response(500)
        )
        mock_nb.delete("http://netbox-test:8080/api/ipam/vlans/402/").mock(
            return_value=httpx.Response(204)
        )

        fail_resp = await app_client.post(
            "/api/v1/requests",
            headers=alice_headers,
            json={
                "tenant": "obs",
                "environment": "staging",
                "description": "Failure counter check",
                "subnet_size": 26,
            },
        )
        assert fail_resp.status_code == 202

    after_fail = await app_client.get("/metrics")
    assert 'netpulse_iac_failures_total{stage="ansible"}' in after_fail.text
    assert 'netpulse_iac_failures_total{stage="rollback"}' in after_fail.text


async def test_structured_json_logging_and_request_id_header(
    app_client: httpx.AsyncClient,
) -> None:
    formatter = JsonLogFormatter()
    correlated_id = "11111111-2222-4333-8444-555555555555"
    token = set_request_id(correlated_id)
    try:
        record = logging.LogRecord(
            name="netpulse.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="observability_probe",
            args=(),
            exc_info=None,
        )
        parsed = json.loads(formatter.format(record))
        assert parsed["request_id"] == correlated_id
        assert parsed["message"] == "observability_probe"
        assert parsed["level"] == "INFO"
        assert "timestamp" in parsed
    finally:
        reset_request_id(token)

    resp = await app_client.get("/metrics", headers={"X-Request-ID": correlated_id})
    assert resp.status_code == 200
    assert resp.headers.get("X-Request-ID") == correlated_id
