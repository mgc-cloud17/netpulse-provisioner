"""Async NetBox v4.1 IPAM/VLAN REST client with compensating rollback."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.core.logging import get_request_id

logger = logging.getLogger("netpulse.netbox")


class NetBoxError(Exception):
    """Base error for NetBox API interactions."""


class NetBoxConfigError(NetBoxError):
    """Raised when required NetBox bootstrap resources or credentials are missing."""


class NetBoxCapacityError(NetBoxError):
    """Raised when NetBox has no available VLANs or IP prefixes in the target pool."""


class NetBoxConnectivityError(NetBoxError):
    """Raised when NetBox cannot be reached or returns an unexpected server error."""


@dataclass(frozen=True, slots=True)
class AllocatedVlan:
    """Allocated VLAN object returned by NetBox."""

    object_id: int
    vid: int
    name: str


@dataclass(frozen=True, slots=True)
class AllocatedPrefix:
    """Allocated IP prefix object returned by NetBox."""

    object_id: int
    prefix: str


class NetBoxClient:
    """Asynchronous REST client for NetBox v4.1 IPAM endpoints."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._external_client = client

    def _base_url(self) -> str:
        return self._settings.netbox_url.rstrip("/")

    def _headers(self, include_auth: bool = True) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if include_auth and self._settings.netbox_api_token:
            headers["Authorization"] = f"Token {self._settings.netbox_api_token}"
        req_id = get_request_id()
        if req_id:
            headers["X-Request-ID"] = req_id
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        request_timeout: float | None = None,
        include_auth: bool = True,
    ) -> httpx.Response:
        effective_timeout = request_timeout or self._settings.netbox_timeout_seconds
        url = f"{self._base_url()}{path}"
        headers = self._headers(include_auth=include_auth)
        try:
            if self._external_client is not None:
                return await self._external_client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                    timeout=effective_timeout,
                )
            async with httpx.AsyncClient(timeout=effective_timeout) as client:
                return await client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                )
        except httpx.HTTPError as exc:
            logger.error("netbox_http_error", extra={"method": method, "path": path})
            raise NetBoxConnectivityError(f"NetBox connection error on {method} {path}") from exc

    async def check_health(self) -> bool:
        """Check NetBox API availability via GET /api/status/."""
        try:
            response = await self._request(
                "GET",
                "/api/status/",
                request_timeout=3.0,
                include_auth=bool(self._settings.netbox_api_token),
            )
            return response.status_code == 200
        except NetBoxConnectivityError:
            return False

    async def get_vlan_group_id(self, slug: str | None = None) -> int:
        """Look up the configured NetBox v4.1 VLAN Group ID by slug."""
        target_slug = slug or self._settings.netbox_vlan_group_slug
        response = await self._request(
            "GET",
            "/api/ipam/vlan-groups/",
            params={"slug": target_slug},
        )
        self._raise_for_auth_or_server(response, "lookup VLAN group")
        data = response.json()
        results = data.get("results", [])
        if not results:
            raise NetBoxConfigError(
                f"NetBox VLAN group '{target_slug}' not found; run bootstrap_netbox.sh"
            )
        return int(results[0]["id"])

    async def allocate_vlan(
        self,
        request_id: uuid.UUID,
        tenant: str,
        environment: str,
        description: str,
        vlan_group_slug: str | None = None,
    ) -> AllocatedVlan:
        """Reserve the next available VLAN (100-999) in the configured VLAN Group."""
        vlan_group_id = await self.get_vlan_group_id(vlan_group_slug)
        short_id = str(request_id).split("-")[0]
        payload = {
            "name": f"np-{tenant}-{environment}-{short_id}",
            "status": "active",
            "description": f"request_id={request_id} | {description}",
        }
        response = await self._request(
            "POST",
            f"/api/ipam/vlan-groups/{vlan_group_id}/available-vlans/",
            json_body=payload,
        )
        if response.status_code in (400, 409):
            raise NetBoxCapacityError(
                f"No available VLANs in group '{vlan_group_slug or self._settings.netbox_vlan_group_slug}': "  # noqa: E501
                f"{response.text[:300]}"
            )
        self._raise_for_auth_or_server(response, "allocate available VLAN")
        obj = _extract_single_object(response.json(), "available-vlans")
        return AllocatedVlan(
            object_id=int(obj["id"]),
            vid=int(obj["vid"]),
            name=str(obj["name"]),
        )

    async def get_parent_prefix_id(self, parent_prefix: str | None = None) -> int:
        """Look up the parent container prefix ID (10.50.0.0/16)."""
        target_prefix = parent_prefix or self._settings.netbox_parent_prefix
        response = await self._request(
            "GET",
            "/api/ipam/prefixes/",
            params={"prefix": target_prefix},
        )
        self._raise_for_auth_or_server(response, "lookup parent prefix")
        data = response.json()
        results = data.get("results", [])
        if not results:
            raise NetBoxConfigError(
                f"NetBox parent prefix '{target_prefix}' not found; run bootstrap_netbox.sh"
            )
        return int(results[0]["id"])

    async def allocate_prefix(
        self,
        request_id: uuid.UUID,
        subnet_size: int,
        netbox_vlan_object_id: int,
        tenant: str,
        environment: str,
        parent_prefix: str | None = None,
    ) -> AllocatedPrefix:
        """Reserve the next available /24 or /26 prefix within the parent block."""
        parent_id = await self.get_parent_prefix_id(parent_prefix)
        payload = {
            "prefix_length": subnet_size,
            "status": "active",
            "vlan": netbox_vlan_object_id,
            "description": f"request_id={request_id} | {tenant}/{environment}",
        }
        response = await self._request(
            "POST",
            f"/api/ipam/prefixes/{parent_id}/available-prefixes/",
            json_body=payload,
        )
        if response.status_code in (400, 409):
            raise NetBoxCapacityError(
                f"No available /{subnet_size} prefixes inside "
                f"'{parent_prefix or self._settings.netbox_parent_prefix}': "
                f"{response.text[:300]}"
            )
        self._raise_for_auth_or_server(response, "allocate available prefix")
        obj = _extract_single_object(response.json(), "available-prefixes")
        return AllocatedPrefix(
            object_id=int(obj["id"]),
            prefix=str(obj["prefix"]),
        )

    async def delete_prefix(self, prefix_object_id: int) -> None:
        """Idempotently delete a NetBox Prefix by object ID (204 or 404)."""
        response = await self._request("DELETE", f"/api/ipam/prefixes/{prefix_object_id}/")
        if response.status_code in (204, 404):
            return
        self._raise_for_auth_or_server(response, f"delete prefix {prefix_object_id}")

    async def delete_vlan(self, vlan_object_id: int) -> None:
        """Idempotently delete a NetBox VLAN by object ID (204 or 404)."""
        response = await self._request("DELETE", f"/api/ipam/vlans/{vlan_object_id}/")
        if response.status_code in (204, 404):
            return
        self._raise_for_auth_or_server(response, f"delete vlan {vlan_object_id}")

    async def release_resources(
        self,
        prefix_object_id: int | None,
        vlan_object_id: int | None,
    ) -> None:
        """Release NetBox resources in reverse dependency order (prefix -> vlan)."""
        errors: list[str] = []
        if prefix_object_id is not None:
            try:
                await self.delete_prefix(prefix_object_id)
            except NetBoxError as exc:
                errors.append(f"prefix={prefix_object_id}: {exc}")

        if vlan_object_id is not None:
            try:
                await self.delete_vlan(vlan_object_id)
            except NetBoxError as exc:
                errors.append(f"vlan={vlan_object_id}: {exc}")

        if errors:
            raise NetBoxError("; ".join(errors))

    @staticmethod
    def _raise_for_auth_or_server(response: httpx.Response, action: str) -> None:
        if response.status_code in (401, 403):
            raise NetBoxConfigError(f"NetBox authentication rejected during {action}")
        if response.status_code >= 500:
            raise NetBoxConnectivityError(
                f"NetBox server error HTTP {response.status_code} during {action}"
            )
        if response.status_code >= 400:
            raise NetBoxError(
                f"NetBox rejected {action} with HTTP {response.status_code}: {response.text[:300]}"
            )


def _extract_single_object(data: Any, endpoint_name: str) -> dict[str, Any]:
    if isinstance(data, list):
        if not data:
            raise NetBoxCapacityError(f"Empty allocation list returned by NetBox {endpoint_name}")
        data = data[0]
    if not isinstance(data, dict):
        raise NetBoxError(f"Unexpected NetBox response format from {endpoint_name}")
    return data
