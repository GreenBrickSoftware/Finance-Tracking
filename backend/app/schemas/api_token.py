from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator


class ApiTokenScope(StrEnum):
    """Explicit least-privilege scopes for fine-grained Bearer API tokens.

    Write scopes do not implicitly grant corresponding read scopes; callers must
    explicitly select each required read:* and/or write:* scope.
    """

    read_debts = "read:debts"
    write_debts = "write:debts"
    read_assets = "read:assets"
    write_assets = "write:assets"
    read_cashflows = "read:cashflows"
    write_cashflows = "write:cashflows"
    read_analytics = "read:analytics"
    read_notifications = "read:notifications"
    write_notifications = "write:notifications"
    read_audit = "read:audit"
    read_export = "read:export"


VALID_API_TOKEN_SCOPES: frozenset[str] = frozenset(scope.value for scope in ApiTokenScope)


class ApiTokenStatus(StrEnum):
    active = "active"
    revoked = "revoked"
    expired = "expired"


class ApiTokenCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    scopes: list[ApiTokenScope] = Field(..., min_length=1)
    expires_in_days: int | None = Field(default=None, ge=1, le=365)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        if "\r" in v or "\n" in v or "\x00" in v:
            raise ValueError("Token name cannot contain newline or control characters")
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Token name cannot be blank")
        return cleaned

    @field_validator("scopes")
    @classmethod
    def deduplicate_scopes(cls, v: list[ApiTokenScope]) -> list[ApiTokenScope]:
        seen: set[ApiTokenScope] = set()
        deduped: list[ApiTokenScope] = []
        for scope in v:
            if scope not in seen:
                seen.add(scope)
                deduped.append(scope)
        if not deduped:
            raise ValueError("At least one scope must be selected")
        return deduped


class ApiTokenResponse(BaseModel):
    id: int
    name: str
    token_prefix: str
    scopes: list[ApiTokenScope]
    status: ApiTokenStatus
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class ApiTokenCreateResponse(ApiTokenResponse):
    token: str
