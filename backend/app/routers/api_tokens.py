from datetime import datetime, timedelta, timezone
import json
import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import (
    get_workspace_owner_id,
    hash_api_token,
    require_cookie_owner,
)
from app.database import get_db
from app.models import ApiToken, User, utcnow
from app.schemas import (
    ApiTokenCreateRequest,
    ApiTokenCreateResponse,
    ApiTokenResponse,
    ApiTokenScope,
    ApiTokenStatus,
    MessageResponse,
)
from app.schemas.api_token import VALID_API_TOKEN_SCOPES
from app.services.audit_service import record_audit

router = APIRouter(prefix="/api/users/tokens", tags=["api-tokens"])

_TOKEN_LIVE_PREFIX = "ft_live_"


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _token_status(token: ApiToken, now: datetime | None = None) -> ApiTokenStatus:
    current = now or utcnow()
    if token.revoked_at is not None:
        return ApiTokenStatus.revoked
    if token.expires_at is not None and _as_utc(token.expires_at) <= current:
        return ApiTokenStatus.expired
    return ApiTokenStatus.active


def _deserialize_scopes(scopes_json: str) -> list[ApiTokenScope]:
    try:
        raw = json.loads(scopes_json)
    except (ValueError, TypeError):
        return []
    if not isinstance(raw, list):
        return []
    result: list[ApiTokenScope] = []
    for item in raw:
        if isinstance(item, str) and item in VALID_API_TOKEN_SCOPES:
            result.append(ApiTokenScope(item))
    return result


def _token_to_response(token: ApiToken, now: datetime | None = None) -> ApiTokenResponse:
    return ApiTokenResponse(
        id=token.id,
        name=token.name,
        token_prefix=token.token_prefix,
        scopes=_deserialize_scopes(token.scopes_json),
        status=_token_status(token, now),
        expires_at=token.expires_at,
        last_used_at=token.last_used_at,
        revoked_at=token.revoked_at,
        created_at=token.created_at,
    )


@router.get("", response_model=list[ApiTokenResponse])
def list_api_tokens(
    current_user: User = Depends(require_cookie_owner),
    db: Session = Depends(get_db),
) -> list[ApiTokenResponse]:
    """List all workspace API tokens without exposing raw tokens or hashes."""
    owner_id = get_workspace_owner_id(current_user)
    tokens = list(
        db.scalars(
            select(ApiToken)
            .where(ApiToken.workspace_owner_id == owner_id)
            .order_by(ApiToken.created_at.desc(), ApiToken.id.desc())
        )
    )
    now = utcnow()
    return [_token_to_response(token, now) for token in tokens]


@router.post(
    "",
    response_model=ApiTokenCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_api_token(
    payload: ApiTokenCreateRequest,
    current_user: User = Depends(require_cookie_owner),
    db: Session = Depends(get_db),
) -> ApiTokenCreateResponse:
    """Create a fine-grained Bearer API token; returns the plaintext token once."""
    owner_id = get_workspace_owner_id(current_user)
    now = utcnow()
    expires_at = (
        now + timedelta(days=payload.expires_in_days)
        if payload.expires_in_days is not None
        else None
    )

    raw_token = f"{_TOKEN_LIVE_PREFIX}{secrets.token_hex(24)}"
    token_prefix = raw_token[:16]
    token_hash = hash_api_token(raw_token)
    scope_values = [scope.value for scope in payload.scopes]

    token_row = ApiToken(
        workspace_owner_id=owner_id,
        created_by_user_id=current_user.id,
        name=payload.name,
        token_prefix=token_prefix,
        token_hash=token_hash,
        scopes_json=json.dumps(scope_values),
        expires_at=expires_at,
        last_used_at=None,
        revoked_at=None,
        created_at=now,
    )
    db.add(token_row)
    db.flush()
    record_audit(
        db,
        workspace_owner_id=owner_id,
        actor_user=current_user,
        action="token.created",
        entity_type="api_token",
        entity_id=token_row.id,
        summary=(
            f"Created API token '{token_row.name}' ({token_row.token_prefix}) "
            f"with scopes: {', '.join(scope_values)}"
        ),
    )
    db.commit()
    db.refresh(token_row)

    base = _token_to_response(token_row, now)
    return ApiTokenCreateResponse(
        **base.model_dump(),
        token=raw_token,
    )


@router.delete("/{token_id}", response_model=MessageResponse)
def revoke_api_token(
    token_id: int,
    current_user: User = Depends(require_cookie_owner),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Revoke an API token immediately so it can no longer authenticate requests."""
    owner_id = get_workspace_owner_id(current_user)
    token_row = db.scalar(
        select(ApiToken).where(
            ApiToken.id == token_id,
            ApiToken.workspace_owner_id == owner_id,
        )
    )
    if token_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="API token not found",
        )

    if token_row.revoked_at is None:
        token_row.revoked_at = utcnow()
        db.add(token_row)
        record_audit(
            db,
            workspace_owner_id=owner_id,
            actor_user=current_user,
            action="token.revoked",
            entity_type="api_token",
            entity_id=token_row.id,
            summary=f"Revoked API token '{token_row.name}' ({token_row.token_prefix})",
        )
        db.commit()

    return MessageResponse(detail="API token revoked")
