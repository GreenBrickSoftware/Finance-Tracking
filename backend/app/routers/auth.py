from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth import (
    clear_session_cookie,
    create_access_token,
    get_current_user,
    hash_password,
    login_rate_limiter,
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
    db.commit()
    db.refresh(user)

    token = create_access_token(user.id, settings)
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

    if user is None or not verify_password(payload.password, user.password_hash):
        login_rate_limiter.record_failure(request, settings)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    login_rate_limiter.clear_failures(request)
    token = create_access_token(user.id, settings)
    set_session_cookie(response, request, token, settings)
    return UserResponse.model_validate(user)


@router.post("/logout", response_model=MessageResponse)
def logout(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    """Clear the authenticated user's session cookie."""
    clear_session_cookie(response, request, settings)
    return MessageResponse(detail="Logged out")


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)) -> UserResponse:
    """Return the currently authenticated user profile."""
    return UserResponse.model_validate(current_user)
