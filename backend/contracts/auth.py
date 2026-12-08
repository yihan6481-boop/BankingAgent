from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .base import StrictModel


class LoginRequest(StrictModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256, repr=False)


class LoginResponse(StrictModel):
    contract_version: Literal["2.0"] = "2.0"
    session_id: str
    access_token: str = Field(repr=False)
    principal: "PrincipalView"
    credential_expires_at: datetime
    credential_hint: str = ""


class PrincipalView(StrictModel):
    principal_id: str
    user_id: int
    display_name: str
    kind: Literal["simulated_user", "legacy_demo", "system"]
    session_protocol: Literal["v1", "v2"]
