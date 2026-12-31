from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import (
    DUMMY_PASSWORD_HASH,
    clear_session_cookie,
    create_access_token,
    decode_access_token_claims,
    get_client_ip,
    get_current_user,
    get_workspace_owner_id,
    hash_password,
    login_rate_limiter,
    register_rate_limiter,
    set_session_cookie,
    verify_password,
)
from app.config import Settings, get_settings
from app.database import get_db
from app.models import User
from app.schemas import (
    AuthConfigResponse,
    MessageResponse,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
)
from app.services.audit_service import record_audit

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/config", response_model=AuthConfigResponse)
def get_auth_config(settings: Settings = Depends(get_settings)) -> AuthConfigResponse:
    """Return public authentication configuration."""
    return AuthConfigResponse(allow_registration=settings.ALLOW_REGISTRATION)


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    payload: UserRegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserResponse:
    """Create a new user account when registration is enabled."""
    if not settings.ALLOW_REGISTRATION:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Registration is disabled",
        )

    reg_keys = (f"ip:{get_client_ip(request, settings)}",)
    register_rate_limiter.check(
        reg_keys,
        max_attempts=settings.REGISTER_RATE_LIMIT_ATTEMPTS,
        window_seconds=settings.REGISTER_RATE_LIMIT_WINDOW_SECONDS,
        detail="Too many registration attempts. Please try again later.",
    )
    register_rate_limiter.record(
        reg_keys,
        window_seconds=settings.REGISTER_RATE_LIMIT_WINDOW_SECONDS,
        max_keys=settings.LOGIN_RATE_LIMIT_MAX_KEYS,
    )

    normalized_username = payload.username.strip()
    normalized_email = str(payload.email).strip().lower()

    existing = db.scalar(
        select(User).where(
            or_(
                func.lower(User.username) == normalized_username.lower(),
                func.lower(User.email) == normalized_email,
            )
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username or email is already registered",
        )

    user = User(
        username=normalized_username,
        email=normalized_email,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    try:
        db.flush()
        record_audit(
            db,
            workspace_owner_id=user.id,
            actor_user=user,
            action="auth.register",
            entity_type="user",
            entity_id=user.id,
            summary=f"Registered account '{user.username}'",
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username or email is already registered",
        ) from exc
    db.refresh(user)

    token = create_access_token(user.id, settings, token_version=user.token_version)
    set_session_cookie(response, request, token, settings)
    return UserResponse.model_validate(user)


@router.post("/login", response_model=UserResponse)
def login(
    payload: UserLoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserResponse:
    """Authenticate an existing user by username or email and set session cookie."""
    login_rate_limiter.check(request, settings)

    identifier = payload.username.strip().lower()
    user = db.scalar(
        select(User).where(
            or_(
                func.lower(User.username) == identifier,
                func.lower(User.email) == identifier,
            )
        )
    )

    # Always execute Argon2id verification to avoid timing-based account enumeration.
    password_valid = verify_password(
        payload.password,
        user.password_hash if user is not None else DUMMY_PASSWORD_HASH,
    )
    if user is None or not password_valid:
        login_rate_limiter.record_failure(request, settings)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    login_rate_limiter.clear_failures(request, settings)
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(user),
        actor_user=user,
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
        summary=f"Signed in as '{user.username}'",
    )
    db.commit()
    token = create_access_token(user.id, settings, token_version=user.token_version)
    set_session_cookie(response, request, token, settings)
    return UserResponse.model_validate(user)


@router.post("/logout", response_model=MessageResponse)
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    """Revoke active JWT sessions for the caller and clear the session cookie."""
    raw_token = request.cookies.get(settings.COOKIE_NAME)
    if raw_token:
        claims = decode_access_token_claims(raw_token, settings)
        if claims is not None:
            user = db.get(User, claims[0])
            if user is not None and int(user.token_version or 1) == claims[1]:
                user.token_version = int(user.token_version or 1) + 1
                db.add(user)
                record_audit(
                    db,
                    workspace_owner_id=get_workspace_owner_id(user),
                    actor_user=user,
                    action="auth.logout",
                    entity_type="user",
                    entity_id=user.id,
                    summary=f"Signed out '{user.username}'",
                )
                db.commit()
    clear_session_cookie(response, request, settings)
    return MessageResponse(detail="Logged out")


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)) -> UserResponse:
    """Return the currently authenticated user profile."""
    return UserResponse.model_validate(current_user)
