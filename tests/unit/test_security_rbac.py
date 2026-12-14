"""Unit tests for PyJWT authentication, password hashing, and strict RBAC."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
import respx

from app.core.config import get_settings
from app.core.security import (
    TokenValidationError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.models.user import User


def test_password_hashing_and_verification() -> None:
    hashed = hash_password("super-secret-pass")
    assert hashed.startswith("$2")
    assert verify_password("super-secret-pass", hashed) is True
    assert verify_password("wrong-pass", hashed) is False
    assert verify_password("super-secret-pass", "invalid-hash") is False


def test_jwt_create_decode_and_reject_invalid_tokens(seeded_users: dict[str, User]) -> None:
    settings = get_settings()
    alice = seeded_users["dev_alice"]
    token, expires_in = create_access_token(alice, settings)
    assert expires_in == settings.jwt_expire_minutes * 60

    claims = decode_access_token(token, settings)
    assert claims["sub"] == str(alice.id)
    assert claims["username"] == "dev_alice"
    assert claims["role"] == "developer"

    # Tampered signature
    tampered = f"{token[:-4]}xxxx"
    with pytest.raises(TokenValidationError):
        decode_access_token(tampered, settings)

    # Expired token
    expired_payload = {
        "sub": str(alice.id),
        "username": alice.username,
        "role": "developer",
        "iat": int((datetime.now(UTC) - timedelta(hours=2)).timestamp()),
        "exp": int((datetime.now(UTC) - timedelta(hours=1)).timestamp()),
    }
    expired_token = jwt.encode(
        expired_payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(TokenValidationError):
        decode_access_token(expired_token, settings)

    # Invalid role claim
    bad_role_payload = {
        "sub": str(alice.id),
        "username": alice.username,
        "role": "superadmin",
        "iat": int(datetime.now(UTC).timestamp()),
        "exp": int((datetime.now(UTC) + timedelta(minutes=15)).timestamp()),
    }
    bad_role_token = jwt.encode(
        bad_role_payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(TokenValidationError):
        decode_access_token(bad_role_token, settings)


async def test_login_endpoint_success_and_invalid_credentials(
    app_client: httpx.AsyncClient,
) -> None:
    ok_resp = await app_client.post(
        "/api/v1/auth/login",
        json={"username": "dev_alice", "password": "alice_test_password"},
    )
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["username"] == "dev_alice"
    assert body["user"]["role"] == "developer"
    assert "X-Request-ID" in ok_resp.headers

    bad_resp = await app_client.post(
        "/api/v1/auth/login",
        json={"username": "dev_alice", "password": "wrong_password"},
    )
    assert bad_resp.status_code == 401


async def test_rbac_isolation_between_developers_and_sre_admin(
    app_client: httpx.AsyncClient,
    alice_headers: dict[str, str],
    charlie_headers: dict[str, str],
    bob_headers: dict[str, str],
) -> None:
    # Unauthenticated requests fail with 401
    unauth = await app_client.get("/api/v1/requests")
    assert unauth.status_code == 401

    with respx.mock(assert_all_called=False) as mock_nb:
        mock_nb.get("http://netbox-test:8080/api/ipam/vlan-groups/?slug=netpulse-vlans").mock(
            return_value=httpx.Response(200, json={"count": 1, "results": [{"id": 1}]})
        )
        mock_nb.post("http://netbox-test:8080/api/ipam/vlan-groups/1/available-vlans/").mock(
            return_value=httpx.Response(201, json={"id": 11, "vid": 100, "name": "np-test"})
        )
        mock_nb.get("http://netbox-test:8080/api/ipam/prefixes/?prefix=10.50.0.0/16").mock(
            return_value=httpx.Response(200, json={"count": 1, "results": [{"id": 2}]})
        )
        mock_nb.post("http://netbox-test:8080/api/ipam/prefixes/2/available-prefixes/").mock(
            return_value=httpx.Response(201, json={"id": 22, "prefix": "10.50.0.0/24"})
        )

        create_resp = await app_client.post(
            "/api/v1/requests",
            headers=alice_headers,
            json={
                "tenant": "payments",
                "environment": "dev",
                "description": "Alice private VLAN",
                "subnet_size": 24,
            },
        )
        assert create_resp.status_code == 202
        alice_req_id = create_resp.json()["request_id"]

    # Charlie cannot see Alice's request in list or detail
    charlie_list = await app_client.get("/api/v1/requests", headers=charlie_headers)
    assert charlie_list.status_code == 200
    assert charlie_list.json()["total"] == 0

    charlie_detail = await app_client.get(
        f"/api/v1/requests/{alice_req_id}",
        headers=charlie_headers,
    )
    assert charlie_detail.status_code == 403

    # Developers cannot access global audit, approve, or deprovision
    dev_audit = await app_client.get("/api/v1/audit", headers=alice_headers)
    assert dev_audit.status_code == 403

    dev_approve = await app_client.post(
        f"/api/v1/requests/{alice_req_id}/approve",
        headers=alice_headers,
    )
    assert dev_approve.status_code == 403

    dev_deprov = await app_client.post(
        f"/api/v1/requests/{alice_req_id}/deprovision",
        headers=alice_headers,
    )
    assert dev_deprov.status_code == 403

    # sre_admin sees everything including audit
    admin_list = await app_client.get("/api/v1/requests", headers=bob_headers)
    assert admin_list.status_code == 200
    assert admin_list.json()["total"] == 1

    admin_detail = await app_client.get(
        f"/api/v1/requests/{alice_req_id}",
        headers=bob_headers,
    )
    assert admin_detail.status_code == 200

    admin_audit = await app_client.get("/api/v1/audit", headers=bob_headers)
    assert admin_audit.status_code == 200
    assert admin_audit.json()["total"] >= 4

    # Unknown request returns 404
    missing = await app_client.get(f"/api/v1/requests/{uuid.uuid4()}", headers=bob_headers)
    assert missing.status_code == 404
