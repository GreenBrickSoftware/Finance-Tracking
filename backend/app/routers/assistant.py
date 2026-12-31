import asyncio
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import (
    assistant_ask_rate_limiter,
    get_current_user,
    get_workspace_owner_id,
    require_cookie_owner,
)
from app.config import Settings, get_settings
from app.database import get_db
from app.models import AiAssistantSettings, User, utcnow
from app.schemas import (
    AiAssistantSettingsResponse,
    AiAssistantSettingsUpdate,
    AiAssistantStatusResponse,
    AssistantAskRequest,
    AssistantAskResponse,
    UserRole,
)
from app.services.assistant_service import (
    AssistantServiceError,
    ask_assistant,
    build_financial_context_snapshot,
)
from app.services.audit_service import record_audit
from app.services.crypto_service import (
    CredentialDecryptionError,
    decrypt_secret,
    encrypt_secret,
)

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


def _canonical_base_url_key(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{parsed.path.rstrip('/')}"


def _settings_to_response(setting: AiAssistantSettings | None) -> AiAssistantSettingsResponse:
    if setting is None:
        return AiAssistantSettingsResponse(
            configured=False,
            enabled=False,
            provider_name="OpenClaw",
            base_url="",
            model="",
            has_api_key=False,
            allow_member_access=True,
            system_instructions="",
            updated_at=None,
        )
    return AiAssistantSettingsResponse(
        configured=True,
        enabled=bool(setting.enabled),
        provider_name=setting.provider_name or "OpenClaw",
        base_url=setting.base_url or "",
        model=setting.model or "",
        has_api_key=bool(setting.api_key_encrypted),
        allow_member_access=bool(setting.allow_member_access),
        system_instructions=setting.system_instructions or "",
        updated_at=setting.updated_at,
    )


@router.get("/settings", response_model=AiAssistantSettingsResponse)
def get_assistant_settings(
    current_user: User = Depends(require_cookie_owner),
    db: Session = Depends(get_db),
) -> AiAssistantSettingsResponse:
    """Return the workspace owner's AI assistant settings without exposing stored API keys."""
    owner_id = get_workspace_owner_id(current_user)
    setting = db.scalar(
        select(AiAssistantSettings).where(AiAssistantSettings.user_id == owner_id)
    )
    return _settings_to_response(setting)


@router.put("/settings", response_model=AiAssistantSettingsResponse)
def upsert_assistant_settings(
    payload: AiAssistantSettingsUpdate,
    current_user: User = Depends(require_cookie_owner),
    db: Session = Depends(get_db),
    app_settings: Settings = Depends(get_settings),
) -> AiAssistantSettingsResponse:
    """Create or update AI assistant settings; binds encrypted API key to base_url."""
    owner_id = get_workspace_owner_id(current_user)
    setting = db.scalar(
        select(AiAssistantSettings).where(AiAssistantSettings.user_id == owner_id)
    )
    now = utcnow()
    enc_keys = app_settings.smtp_encryption_keys
    primary_key = enc_keys[0] if enc_keys else app_settings.SECRET_KEY

    if setting is None:
        encrypted_api_key: str | None = None
        if payload.api_key and not payload.clear_api_key:
            encrypted_api_key = encrypt_secret(
                payload.api_key,
                primary_key,
                user_id=owner_id,
            )
        setting = AiAssistantSettings(
            user_id=owner_id,
            enabled=payload.enabled,
            provider_name=payload.provider_name,
            base_url=payload.base_url,
            model=payload.model,
            api_key_encrypted=encrypted_api_key,
            allow_member_access=payload.allow_member_access,
            system_instructions=payload.system_instructions,
            updated_at=now,
        )
        db.add(setting)
    else:
        base_url_changed = _canonical_base_url_key(setting.base_url) != _canonical_base_url_key(
            payload.base_url
        )
        setting.enabled = payload.enabled
        setting.provider_name = payload.provider_name
        setting.base_url = payload.base_url
        setting.model = payload.model
        setting.allow_member_access = payload.allow_member_access
        setting.system_instructions = payload.system_instructions

        if payload.clear_api_key:
            setting.api_key_encrypted = None
        elif payload.api_key:
            setting.api_key_encrypted = encrypt_secret(
                payload.api_key,
                primary_key,
                user_id=owner_id,
            )
        elif base_url_changed:
            # Bind stored API key to base_url: changing endpoint without supplying a new key clears it.
            setting.api_key_encrypted = None

        setting.updated_at = now
        db.add(setting)

    db.flush()
    record_audit(
        db,
        workspace_owner_id=owner_id,
        actor_user=current_user,
        action="assistant.settings_updated",
        entity_type="assistant_settings",
        entity_id=setting.id,
        summary=(
            f"Updated AI assistant settings (enabled={bool(setting.enabled)}, "
            f"provider='{setting.provider_name}', "
            f"allow_member_access={bool(setting.allow_member_access)})"
        ),
    )
    db.commit()
    db.refresh(setting)
    return _settings_to_response(setting)


@router.get("/status", response_model=AiAssistantStatusResponse)
def get_assistant_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AiAssistantStatusResponse:
    """Return whether the AI assistant is enabled and available for the current user."""
    owner_id = get_workspace_owner_id(current_user)
    setting = db.scalar(
        select(AiAssistantSettings).where(AiAssistantSettings.user_id == owner_id)
    )
    if setting is None:
        return AiAssistantStatusResponse(
            enabled=False,
            available=False,
            provider_name="OpenClaw",
            model="",
        )

    is_owner = current_user.role == UserRole.owner.value
    ready = bool(setting.enabled and setting.base_url.strip() and setting.model.strip())
    available = ready and (is_owner or bool(setting.allow_member_access))
    return AiAssistantStatusResponse(
        enabled=bool(setting.enabled),
        available=available,
        provider_name=setting.provider_name or "OpenClaw",
        model=setting.model or "",
    )


@router.post("/ask", response_model=AssistantAskResponse)
async def ask_ai_assistant(
    payload: AssistantAskRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    app_settings: Settings = Depends(get_settings),
) -> AssistantAskResponse:
    """Proxy a read-only question with compact financial context to the configured AI provider."""
    owner_id = get_workspace_owner_id(current_user)
    setting = db.scalar(
        select(AiAssistantSettings).where(AiAssistantSettings.user_id == owner_id)
    )
    if setting is None or not setting.enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="AI assistant is not enabled for this workspace.",
        )

    is_owner = current_user.role == UserRole.owner.value
    if not is_owner and not setting.allow_member_access:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace owner has disabled AI assistant access for members.",
        )

    base_url = (setting.base_url or "").strip()
    model = (setting.model or "").strip()
    provider_name = (setting.provider_name or "OpenClaw").strip() or "OpenClaw"
    system_instructions = (setting.system_instructions or "").strip()
    if not base_url or not model:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="AI assistant base URL and model must be configured.",
        )

    ask_keys = (f"user:{current_user.id}",)
    assistant_ask_rate_limiter.check(
        ask_keys,
        max_attempts=app_settings.ASSISTANT_ASK_RATE_LIMIT_ATTEMPTS,
        window_seconds=app_settings.ASSISTANT_ASK_RATE_LIMIT_WINDOW_SECONDS,
        detail="Too many AI assistant requests. Please wait a moment and try again.",
    )
    assistant_ask_rate_limiter.record(
        ask_keys,
        window_seconds=app_settings.ASSISTANT_ASK_RATE_LIMIT_WINDOW_SECONDS,
        max_keys=app_settings.LOGIN_RATE_LIMIT_MAX_KEYS,
    )

    api_key: str | None = None
    if setting.api_key_encrypted:
        try:
            enc_keys = app_settings.smtp_encryption_keys
            api_key = decrypt_secret(
                setting.api_key_encrypted,
                enc_keys[0] if enc_keys else "",
                fallback_keys=enc_keys[1:],
                user_id=owner_id,
            )
        except CredentialDecryptionError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unable to decrypt saved AI assistant API key. Please re-enter and save your API key.",
            ) from exc

    snapshot = build_financial_context_snapshot(db, owner_id)
    # Release any open SQLite read transaction before awaiting outbound HTTP I/O.
    db.rollback()

    try:
        return await asyncio.to_thread(
            ask_assistant,
            base_url=base_url,
            model=model,
            provider_name=provider_name,
            api_key=api_key,
            snapshot=snapshot,
            question=payload.question,
            history=payload.history,
            system_instructions=system_instructions,
            session_user=f"finance-tracking:{current_user.role}:{current_user.username}",
            allow_private_hosts=app_settings.ASSISTANT_ALLOW_PRIVATE_HOSTS,
        )
    except AssistantServiceError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
        ) from None
