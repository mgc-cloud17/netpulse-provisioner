"""End-to-end integration tests for provisioning, rollback, deprovisioning, and AnsibleService."""

from __future__ import annotations

import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.models.user import User
from app.services import ansible_service as ansible_module
from app.services.ansible_service import AnsibleService
from tests.conftest import make_ansible_result


def _mock_netbox_happy(
    mock_nb: respx.MockRouter,
    *,
    vlan_obj_id: int = 42,
    vid: int = 105,
    prefix_obj_id: int = 99,
    prefix: str = "10.50.0.0/24",
) -> None:
    mock_nb.get("http://netbox-test:8080/api/ipam/vlan-groups/?slug=netpulse-vlans").mock(
        return_value=httpx.Response(200, json={"count": 1, "results": [{"id": 10}]})
    )
    mock_nb.post("http://netbox-test:8080/api/ipam/vlan-groups/10/available-vlans/").mock(
        return_value=httpx.Response(201, json={"id": vlan_obj_id, "vid": vid, "name": "np-test"})
    )
    mock_nb.get("http://netbox-test:8080/api/ipam/prefixes/?prefix=10.50.0.0/16").mock(
        return_value=httpx.Response(200, json={"count": 1, "results": [{"id": 20}]})
    )
    mock_nb.post("http://netbox-test:8080/api/ipam/prefixes/20/available-prefixes/").mock(
        return_value=httpx.Response(201, json={"id": prefix_obj_id, "prefix": prefix})
    )


async def test_end_to_end_provisioning_and_decommissioning_24_and_26(
    app_client: httpx.AsyncClient,
    alice_headers: dict[str, str],
    bob_headers: dict[str, str],
    mock_ansible_service: AsyncMock,
) -> None:
    with respx.mock(assert_all_called=True) as mock_nb:
        _mock_netbox_happy(
            mock_nb,
            vlan_obj_id=42,
            vid=105,
            prefix_obj_id=99,
            prefix="10.50.0.64/26",
        )

        create_resp = await app_client.post(
            "/api/v1/requests",
            headers=alice_headers,
            json={
                "tenant": "checkout",
                "environment": "dev",
                "description": "Isolated payment /26 VLAN",
                "subnet_size": 26,
            },
        )
        assert create_resp.status_code == 202
        req_id = create_resp.json()["request_id"]

    # FastAPI BackgroundTasks run before AsyncClient receives/completes in ASGI transport
    detail_resp = await app_client.get(f"/api/v1/requests/{req_id}", headers=alice_headers)
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["status"] == "COMPLETED"
    assert detail["vlan_id"] == 105
    assert detail["ip_prefix"] == "10.50.0.64/26"
    assert detail["gateway_ip"] == "10.50.0.65"
    assert detail["rollback_status"] == "NOT_NEEDED"
    assert detail["allocation"]["allocation_status"] == "ACTIVE"
    assert detail["allocation"]["edge_interface_name"] == "eth0.105"
    assert [t["to_state"] for t in detail["transitions"]] == [
        "PENDING",
        "VALIDATING",
        "PROVISIONING",
        "COMPLETED",
    ]
    assert len(detail["execution_logs"]) == 1
    assert detail["execution_logs"][0]["playbook_name"] == "provision_vlan.yml"
    assert detail["execution_logs"][0]["return_code"] == 0

    mock_ansible_service.run_provision_vlan.assert_awaited_once_with(
        request_id=req_id,
        vlan_id=105,
        ip_prefix="10.50.0.64/26",
        gateway_ip="10.50.0.65",
        prefix_length=26,
        tenant="checkout",
        environment="dev",
    )

    # Deprovision as sre_admin -> DEPROVISIONING -> DEPROVISIONED
    with respx.mock(assert_all_called=True) as mock_nb:
        mock_nb.delete("http://netbox-test:8080/api/ipam/prefixes/99/").mock(
            return_value=httpx.Response(204)
        )
        mock_nb.delete("http://netbox-test:8080/api/ipam/vlans/42/").mock(
            return_value=httpx.Response(204)
        )
        deprov_resp = await app_client.post(
            f"/api/v1/requests/{req_id}/deprovision",
            headers=bob_headers,
            json={"reason": "Service retired"},
        )
        assert deprov_resp.status_code == 202

    after_deprov = await app_client.get(f"/api/v1/requests/{req_id}", headers=bob_headers)
    assert after_deprov.status_code == 200
    after_data = after_deprov.json()
    assert after_data["status"] == "DEPROVISIONED"
    assert after_data["allocation"]["allocation_status"] == "RELEASED"
    assert after_data["allocation"]["released_at"] is not None
    assert [t["to_state"] for t in after_data["transitions"]] == [
        "PENDING",
        "VALIDATING",
        "PROVISIONING",
        "COMPLETED",
        "DEPROVISIONING",
        "DEPROVISIONED",
    ]
    assert len(after_data["execution_logs"]) == 2

    # Repeated deprovision on DEPROVISIONED must return 409 Conflict
    repeat_deprov = await app_client.post(
        f"/api/v1/requests/{req_id}/deprovision",
        headers=bob_headers,
    )
    assert repeat_deprov.status_code == 409


async def test_ansible_failure_triggers_compensating_netbox_rollback(
    app_client: httpx.AsyncClient,
    alice_headers: dict[str, str],
    mock_ansible_service: AsyncMock,
) -> None:
    mock_ansible_service.run_provision_vlan.return_value = make_ansible_result(
        operation_type="provision",
        playbook_name="provision_vlan.yml",
        runner_status="failed",
        return_code=2,
        stdout="TASK [Assign gateway] fatal",
        stderr="unreachable target-edge-node",
    )

    with respx.mock(assert_all_called=True) as mock_nb:
        _mock_netbox_happy(
            mock_nb,
            vlan_obj_id=77,
            vid=130,
            prefix_obj_id=88,
            prefix="10.50.5.0/24",
        )
        mock_nb.delete("http://netbox-test:8080/api/ipam/prefixes/88/").mock(
            return_value=httpx.Response(204)
        )
        mock_nb.delete("http://netbox-test:8080/api/ipam/vlans/77/").mock(
            return_value=httpx.Response(204)
        )

        resp = await app_client.post(
            "/api/v1/requests",
            headers=alice_headers,
            json={
                "tenant": "billing",
                "environment": "staging",
                "description": "Should rollback on ansible failure",
                "subnet_size": 24,
            },
        )
        assert resp.status_code == 202
        req_id = resp.json()["request_id"]

    detail = (await app_client.get(f"/api/v1/requests/{req_id}", headers=alice_headers)).json()
    assert detail["status"] == "FAILED"
    assert detail["rollback_status"] == "COMPLETED"
    assert "rc=2" in detail["error_message"]
    assert detail["allocation"]["allocation_status"] == "ROLLED_BACK"
    assert detail["execution_logs"][0]["return_code"] == 2
    assert "unreachable" in detail["execution_logs"][0]["stderr"]


async def test_ansible_rollback_failure_marks_rollback_failed(
    app_client: httpx.AsyncClient,
    alice_headers: dict[str, str],
    mock_ansible_service: AsyncMock,
) -> None:
    mock_ansible_service.run_provision_vlan.return_value = make_ansible_result(
        operation_type="provision",
        playbook_name="provision_vlan.yml",
        runner_status="timeout",
        return_code=None,
        stdout="",
        stderr="Timed out after 120s",
    )

    with respx.mock(assert_all_called=True) as mock_nb:
        _mock_netbox_happy(mock_nb, vlan_obj_id=501, vid=200, prefix_obj_id=601)
        mock_nb.delete("http://netbox-test:8080/api/ipam/prefixes/601/").mock(
            return_value=httpx.Response(500)
        )
        mock_nb.delete("http://netbox-test:8080/api/ipam/vlans/501/").mock(
            return_value=httpx.Response(204)
        )

        resp = await app_client.post(
            "/api/v1/requests",
            headers=alice_headers,
            json={
                "tenant": "billing",
                "environment": "qa",
                "description": "Timeout and NetBox 500 during rollback",
                "subnet_size": 24,
            },
        )
        assert resp.status_code == 202
        req_id = resp.json()["request_id"]

    detail = (await app_client.get(f"/api/v1/requests/{req_id}", headers=alice_headers)).json()
    assert detail["status"] == "FAILED"
    assert detail["rollback_status"] == "ROLLBACK_FAILED"
    assert detail["allocation"]["allocation_status"] == "ROLLBACK_FAILED"


async def test_deprovision_failure_preserves_netbox_and_allows_safe_retry(
    app_client: httpx.AsyncClient,
    alice_headers: dict[str, str],
    bob_headers: dict[str, str],
    mock_ansible_service: AsyncMock,
) -> None:
    with respx.mock(assert_all_called=True) as mock_nb:
        _mock_netbox_happy(mock_nb, vlan_obj_id=31, vid=144, prefix_obj_id=61)
        req_id = (
            await app_client.post(
                "/api/v1/requests",
                headers=alice_headers,
                json={
                    "tenant": "analytics",
                    "environment": "dev",
                    "description": "Retry deprovision scenario",
                    "subnet_size": 24,
                },
            )
        ).json()["request_id"]

    # First deprovision attempt fails on target node -> NetBox MUST NOT be called
    mock_ansible_service.run_deprovision_vlan.return_value = make_ansible_result(
        operation_type="deprovision",
        playbook_name="deprovision_vlan.yml",
        runner_status="failed",
        return_code=4,
        stdout="",
        stderr="SSH connection reset",
    )
    with respx.mock(assert_all_called=True):
        fail_resp = await app_client.post(
            f"/api/v1/requests/{req_id}/deprovision",
            headers=bob_headers,
        )
        assert fail_resp.status_code == 202

    mid_detail = (await app_client.get(f"/api/v1/requests/{req_id}", headers=bob_headers)).json()
    assert mid_detail["status"] == "FAILED"
    assert mid_detail["allocation"]["allocation_status"] == "ACTIVE"

    # Second attempt succeeds -> cleans edge and releases NetBox
    mock_ansible_service.run_deprovision_vlan.return_value = make_ansible_result(
        operation_type="deprovision",
        playbook_name="deprovision_vlan.yml",
        runner_status="successful",
        return_code=0,
    )
    with respx.mock(assert_all_called=True) as mock_nb:
        mock_nb.delete("http://netbox-test:8080/api/ipam/prefixes/61/").mock(
            return_value=httpx.Response(204)
        )
        mock_nb.delete("http://netbox-test:8080/api/ipam/vlans/31/").mock(
            return_value=httpx.Response(204)
        )
        retry_resp = await app_client.post(
            f"/api/v1/requests/{req_id}/deprovision",
            headers=bob_headers,
            json={"reason": "Retry after node recovered"},
        )
        assert retry_resp.status_code == 202

    final_detail = (await app_client.get(f"/api/v1/requests/{req_id}", headers=bob_headers)).json()
    assert final_detail["status"] == "DEPROVISIONED"
    assert final_detail["allocation"]["allocation_status"] == "RELEASED"


async def test_quota_limit_and_approval_flow(
    app_client: httpx.AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    seeded_users: dict[str, User],
    alice_headers: dict[str, str],
    bob_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Lower Alice's quota to 1 active VLAN
    async with db_session_factory() as session:
        user = await session.get(User, seeded_users["dev_alice"].id)
        assert user is not None
        user.max_active_vlans = 1
        await session.commit()

    with respx.mock(assert_all_called=True) as mock_nb:
        _mock_netbox_happy(mock_nb, vlan_obj_id=12, vid=112, prefix_obj_id=22)
        first = await app_client.post(
            "/api/v1/requests",
            headers=alice_headers,
            json={
                "tenant": "core",
                "environment": "dev",
                "description": "First VLAN consumes quota",
                "subnet_size": 24,
            },
        )
        assert first.status_code == 202

    # Second request fails quota check without touching NetBox
    with respx.mock(assert_all_called=True):
        second = await app_client.post(
            "/api/v1/requests",
            headers=alice_headers,
            json={
                "tenant": "core",
                "environment": "dev",
                "description": "Second VLAN exceeds quota",
                "subnet_size": 24,
            },
        )
        assert second.status_code == 202
        second_id = second.json()["request_id"]

    second_detail = (
        await app_client.get(f"/api/v1/requests/{second_id}", headers=alice_headers)
    ).json()
    assert second_detail["status"] == "FAILED"
    assert "Quota exceeded" in second_detail["error_message"]

    # Approval flow for prod environment
    monkeypatch.setenv("APPROVAL_REQUIRED_ENVIRONMENTS", "prod")
    get_settings.cache_clear()
    async with db_session_factory() as session:
        user = await session.get(User, seeded_users["dev_alice"].id)
        assert user is not None
        user.max_active_vlans = 5
        await session.commit()

    prod_req = await app_client.post(
        "/api/v1/requests",
        headers=alice_headers,
        json={
            "tenant": "core",
            "environment": "prod",
            "description": "Prod VLAN requiring approval",
            "subnet_size": 24,
        },
    )
    assert prod_req.status_code == 202
    assert prod_req.json()["requires_approval"] is True
    assert prod_req.json()["status"] == "PENDING"

    prod_id = prod_req.json()["request_id"]
    with respx.mock(assert_all_called=True) as mock_nb:
        _mock_netbox_happy(
            mock_nb,
            vlan_obj_id=81,
            vid=181,
            prefix_obj_id=91,
            prefix="10.50.9.0/24",
        )
        approved = await app_client.post(
            f"/api/v1/requests/{prod_id}/approve",
            headers=bob_headers,
        )
        assert approved.status_code == 202

    prod_detail = (await app_client.get(f"/api/v1/requests/{prod_id}", headers=bob_headers)).json()
    assert prod_detail["status"] == "COMPLETED"
    assert prod_detail["requires_approval"] is False


async def test_ansible_service_runner_execution_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc = AnsibleService(get_settings())
    captured_kwargs: dict[str, object] = {}

    def _fake_runner_ok(**kwargs: object) -> SimpleNamespace:
        captured_kwargs.update(kwargs)
        return SimpleNamespace(status="successful", rc=0, stdout="ok=5", stderr="")

    monkeypatch.setattr(
        ansible_module,
        "ansible_runner",
        SimpleNamespace(run=_fake_runner_ok),
    )
    res_ok = await svc.run_provision_vlan(
        request_id=str(uuid.uuid4()),
        vlan_id=150,
        ip_prefix="10.50.4.0/24",
        gateway_ip="10.50.4.1",
        prefix_length=24,
        tenant="core",
        environment="dev",
    )
    assert res_ok.succeeded is True
    assert res_ok.return_code == 0
    assert res_ok.stdout == "ok=5"
    assert str(captured_kwargs["playbook"]).endswith("provision_vlan.yml")

    def _fake_runner_slow(**_kwargs: object) -> SimpleNamespace:
        time.sleep(0.5)
        return SimpleNamespace(status="successful", rc=0, stdout="", stderr="")

    monkeypatch.setattr(
        ansible_module,
        "ansible_runner",
        SimpleNamespace(run=_fake_runner_slow),
    )
    res_timeout = await svc.run_playbook(
        "deprovision",
        "deprovision_vlan.yml",
        {"vlan_id": 150},
        timeout_seconds=0.05,  # type: ignore[arg-type]
    )
    assert res_timeout.succeeded is False
    assert res_timeout.runner_status == "timeout"
    assert res_timeout.return_code is None
