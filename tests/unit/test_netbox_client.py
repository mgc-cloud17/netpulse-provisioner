"""Unit tests for NetBoxClient (NetBox v4.1 REST integration and rollback)."""

from __future__ import annotations

import uuid

import httpx
import pytest
import respx

from app.core.config import get_settings
from app.services.netbox_client import (
    NetBoxCapacityError,
    NetBoxClient,
    NetBoxConfigError,
    NetBoxError,
)


async def test_netbox_allocate_vlan_and_prefix_success() -> None:
    settings = get_settings()
    req_id = uuid.uuid4()
    client = NetBoxClient(settings)

    with respx.mock(assert_all_called=True) as mock_nb:
        mock_nb.get("http://netbox-test:8080/api/ipam/vlan-groups/?slug=netpulse-vlans").mock(
            return_value=httpx.Response(200, json={"count": 1, "results": [{"id": 7}]})
        )
        mock_nb.post("http://netbox-test:8080/api/ipam/vlan-groups/7/available-vlans/").mock(
            return_value=httpx.Response(201, json={"id": 101, "vid": 120, "name": "np-test"})
        )
        mock_nb.get("http://netbox-test:8080/api/ipam/prefixes/?prefix=10.50.0.0/16").mock(
            return_value=httpx.Response(200, json={"count": 1, "results": [{"id": 9}]})
        )
        mock_nb.post("http://netbox-test:8080/api/ipam/prefixes/9/available-prefixes/").mock(
            return_value=httpx.Response(201, json=[{"id": 202, "prefix": "10.50.2.0/24"}])
        )

        vlan = await client.allocate_vlan(req_id, "payments", "dev", "Checkout API")
        prefix = await client.allocate_prefix(req_id, 24, vlan.object_id, "payments", "dev")

    assert vlan.object_id == 101
    assert vlan.vid == 120
    assert prefix.object_id == 202
    assert prefix.prefix == "10.50.2.0/24"


async def test_netbox_capacity_and_config_errors() -> None:
    settings = get_settings()
    req_id = uuid.uuid4()
    client = NetBoxClient(settings)

    with respx.mock(assert_all_called=True) as mock_nb:
        mock_nb.get("http://netbox-test:8080/api/ipam/vlan-groups/?slug=netpulse-vlans").mock(
            return_value=httpx.Response(200, json={"count": 0, "results": []})
        )
        with pytest.raises(NetBoxConfigError):
            await client.get_vlan_group_id()

    with respx.mock(assert_all_called=True) as mock_nb:
        mock_nb.get("http://netbox-test:8080/api/ipam/vlan-groups/?slug=netpulse-vlans").mock(
            return_value=httpx.Response(200, json={"count": 1, "results": [{"id": 7}]})
        )
        mock_nb.post("http://netbox-test:8080/api/ipam/vlan-groups/7/available-vlans/").mock(
            return_value=httpx.Response(400, json={"detail": "No available VLANs"})
        )
        with pytest.raises(NetBoxCapacityError):
            await client.allocate_vlan(req_id, "payments", "dev", "Exhausted")


async def test_netbox_release_resources_reverse_order_and_404_idempotency() -> None:
    settings = get_settings()
    client = NetBoxClient(settings)
    call_order: list[str] = []

    def _del_prefix(_request: httpx.Request) -> httpx.Response:
        call_order.append("prefix")
        return httpx.Response(204)

    def _del_vlan(_request: httpx.Request) -> httpx.Response:
        call_order.append("vlan")
        return httpx.Response(404)

    with respx.mock(assert_all_called=True) as mock_nb:
        mock_nb.delete("http://netbox-test:8080/api/ipam/prefixes/202/").mock(
            side_effect=_del_prefix
        )
        mock_nb.delete("http://netbox-test:8080/api/ipam/vlans/101/").mock(side_effect=_del_vlan)
        await client.release_resources(202, 101)

    assert call_order == ["prefix", "vlan"]

    # If prefix delete fails with 500, vlan deletion is still attempted and NetBoxError raised
    with respx.mock(assert_all_called=True) as mock_nb:
        mock_nb.delete("http://netbox-test:8080/api/ipam/prefixes/202/").mock(
            return_value=httpx.Response(500)
        )
        mock_nb.delete("http://netbox-test:8080/api/ipam/vlans/101/").mock(
            return_value=httpx.Response(204)
        )
        with pytest.raises(NetBoxError):
            await client.release_resources(202, 101)
