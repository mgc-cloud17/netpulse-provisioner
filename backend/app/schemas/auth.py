"""Authentication and user profile schemas."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["developer", "sre_admin"]


class LoginRequest(BaseModel):
    """Credentials payload for POST /api/v1/auth/login."""

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1)


class UserProfile(BaseModel):
    """Authenticated user metadata returned alongside tokens."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    role: Role
    max_active_vlans: int


class TokenResponse(BaseModel):
    """JWT token response payload."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int
    user: UserProfile
