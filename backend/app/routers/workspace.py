from datetime import datetime, timedelta, timezone
import hashlib
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import (
    create_access_token,
    get_workspace_owner_id,
    hash_password,
    login_rate_limiter,
    require_owner,
    set_session_cookie,
)
from app.config import Settings, get_settings
from app.database import get_db
from app.models import EmailNotificationSettings, User, WorkspaceInvite
from app.schemas import (
    MemberRole,
    MessageResponse,
    UserResponse,
    UserRole,
    WorkspaceInviteAcceptRequest,
    WorkspaceInviteCreateRequest,
    WorkspaceInviteCreateResponse,
    WorkspaceInvitePublicResponse,
    WorkspaceInviteResponse,
    WorkspaceInviteStatus,
    WorkspaceMemberCreateRequest,
    WorkspaceMemberUpdateRequest,
)
from app.services.audit_service import record_audit
from app.services.crypto_service import CredentialDecryptionError, decrypt_secret
from app.services.email_service import (
    EmailDeliveryError,
    SmtpRelayConfig,
    render_invite_email,
    send_email,
)

router = APIRouter(tags=["workspace"])

_ROLE_LABELS: dict[str, str] = {
    MemberRole.full.value: "Full",
    MemberRole.read_only.value: "Read Only",
}


def _hash_invite_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _invite_status(invite: WorkspaceInvite, now: datetime | None = None) -> WorkspaceInviteStatus:
    current = now or datetime.now(timezone.utc)
    if invite.accepted_at is not None:
        return WorkspaceInviteStatus.accepted
    if invite.revoked_at is not None:
        return WorkspaceInviteStatus.revoked
    if _as_utc(invite.expires_at) <= current:
        return WorkspaceInviteStatus.expired
    return WorkspaceInviteStatus.pending


def _invite_to_response(invite: WorkspaceInvite, now: datetime | None = None) -> WorkspaceInviteResponse:
    return WorkspaceInviteResponse(
        id=invite.id,
        email=invite.email,
        role=MemberRole(invite.role),
        status=_invite_status(invite, now),
        expires_at=invite.expires_at,
        accepted_at=invite.accepted_at,
        revoked_at=invite.revoked_at,
        created_at=invite.created_at,
    )


def _build_invite_url(request: Request, raw_token: str) -> str:
    forwarded_proto = request.headers.get("x-forwarded-proto")
    scheme = (
        forwarded_proto.split(",")[0].strip().lower()
        if forwarded_proto
        else request.url.scheme.lower()
    )
    if scheme not in ("http", "https"):
        scheme = "http"
    forwarded_host = request.headers.get("x-forwarded-host")
    host = (
        forwarded_host.split(",")[0].strip()
        if forwarded_host
        else (request.headers.get("host") or request.url.netloc)
    )
    return f"{scheme}://{host}/#/invite/{raw_token}"


def _get_member_or_404(db: Session, member_id: int, workspace_owner_id: int) -> User:
    member = db.scalar(
        select(User).where(
            User.id == member_id,
            User.workspace_owner_id == workspace_owner_id,
        )
    )
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace member not found",
        )
    return member


def _get_valid_invite_or_error(db: Session, raw_token: str) -> WorkspaceInvite:
    cleaned = raw_token.strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found",
        )

    invite = db.scalar(
        select(WorkspaceInvite).where(WorkspaceInvite.token_hash == _hash_invite_token(cleaned))
    )
    if invite is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found",
        )

    invite_status = _invite_status(invite)
    if invite_status == WorkspaceInviteStatus.accepted:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Invitation has already been accepted",
        )
    if invite_status == WorkspaceInviteStatus.revoked:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Invitation has been revoked",
        )
    if invite_status == WorkspaceInviteStatus.expired:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Invitation has expired",
        )
    return invite


# ---------------------------------------------------------------------------
# Owner-only workspace member management
# ---------------------------------------------------------------------------


@router.get("/api/users/members", response_model=list[UserResponse])
def list_workspace_members(
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
) -> list[UserResponse]:
    """List the workspace owner and all assigned member accounts."""
    owner_id = get_workspace_owner_id(current_user)
    users = list(
        db.scalars(
            select(User)
            .where(or_(User.id == owner_id, User.workspace_owner_id == owner_id))
            .order_by(User.id.asc())
        )
    )
    return [UserResponse.model_validate(u) for u in users]


@router.post(
    "/api/users/members",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_workspace_member(
    payload: WorkspaceMemberCreateRequest,
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
) -> UserResponse:
    """Directly create a Full or Read Only member account inside the owner's workspace."""
    owner_id = get_workspace_owner_id(current_user)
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

    member = User(
        username=normalized_username,
        email=normalized_email,
        password_hash=hash_password(payload.password),
        role=payload.role.value,
        workspace_owner_id=owner_id,
    )
    db.add(member)
    try:
        db.flush()
        record_audit(
            db,
            workspace_owner_id=owner_id,
            actor_user=current_user,
            action="member.created",
            entity_type="member",
            entity_id=member.id,
            summary=f"Created workspace member '{member.username}' ({member.role})",
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username or email is already registered",
        ) from exc
    db.refresh(member)
    return UserResponse.model_validate(member)


@router.patch("/api/users/members/{member_id}", response_model=UserResponse)
def update_workspace_member(
    member_id: int,
    payload: WorkspaceMemberUpdateRequest,
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
) -> UserResponse:
    """Update a workspace member's role and/or reset their password."""
    owner_id = get_workspace_owner_id(current_user)
    if member_id == owner_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Owner role and password cannot be modified through member management",
        )

    member = _get_member_or_404(db, member_id, owner_id)
    changes: list[str] = []
    if payload.role is not None:
        member.role = payload.role.value
        changes.append(f"role={member.role}")
    if payload.password is not None:
        member.password_hash = hash_password(payload.password)
        member.token_version = (member.token_version or 1) + 1
        changes.append("password reset")

    db.add(member)
    if changes:
        record_audit(
            db,
            workspace_owner_id=owner_id,
            actor_user=current_user,
            action="member.updated",
            entity_type="member",
            entity_id=member.id,
            summary=f"Updated workspace member '{member.username}' ({', '.join(changes)})",
        )
    db.commit()
    db.refresh(member)
    return UserResponse.model_validate(member)


@router.delete("/api/users/members/{member_id}", response_model=MessageResponse)
def delete_workspace_member(
    member_id: int,
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Remove a member account from the owner's workspace without affecting workspace data."""
    owner_id = get_workspace_owner_id(current_user)
    if member_id == owner_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot remove the workspace owner",
        )

    member = _get_member_or_404(db, member_id, owner_id)
    removed_id = member.id
    removed_username = member.username
    db.delete(member)
    record_audit(
        db,
        workspace_owner_id=owner_id,
        actor_user=current_user,
        action="member.removed",
        entity_type="member",
        entity_id=removed_id,
        summary=f"Removed workspace member '{removed_username}'",
    )
    db.commit()
    return MessageResponse(detail="Member removed")


# ---------------------------------------------------------------------------
# Owner-only workspace invitation management
# ---------------------------------------------------------------------------


@router.get("/api/users/invites", response_model=list[WorkspaceInviteResponse])
def list_workspace_invites(
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
) -> list[WorkspaceInviteResponse]:
    """List invitations created for the owner's workspace (never exposing raw tokens)."""
    owner_id = get_workspace_owner_id(current_user)
    invites = list(
        db.scalars(
            select(WorkspaceInvite)
            .where(WorkspaceInvite.workspace_owner_id == owner_id)
            .order_by(WorkspaceInvite.created_at.desc(), WorkspaceInvite.id.desc())
        )
    )
    now = datetime.now(timezone.utc)
    return [_invite_to_response(inv, now) for inv in invites]


@router.post(
    "/api/users/invites",
    response_model=WorkspaceInviteCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_workspace_invite(
    payload: WorkspaceInviteCreateRequest,
    request: Request,
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> WorkspaceInviteCreateResponse:
    """Create an invitation link for a Full or Read Only member, optionally sending via SMTP."""
    owner_id = get_workspace_owner_id(current_user)
    normalized_email = str(payload.email).strip().lower()

    existing_user = db.scalar(
        select(User).where(func.lower(User.email) == normalized_email)
    )
    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email is already registered",
        )

    now = datetime.now(timezone.utc)
    raw_token = secrets.token_urlsafe(32)
    invite = WorkspaceInvite(
        workspace_owner_id=owner_id,
        created_by_user_id=current_user.id,
        email=normalized_email,
        role=payload.role.value,
        token_hash=_hash_invite_token(raw_token),
        expires_at=now + timedelta(days=payload.expires_in_days),
    )
    db.add(invite)
    db.flush()
    record_audit(
        db,
        workspace_owner_id=owner_id,
        actor_user=current_user,
        action="invite.created",
        entity_type="invite",
        entity_id=invite.id,
        summary=f"Created {invite.role} invite for '{invite.email}'",
    )
    db.commit()
    db.refresh(invite)

    invite_url = _build_invite_url(request, raw_token)
    email_sent = False
    email_error: str | None = None

    if payload.send_email:
        smtp_setting = db.scalar(
            select(EmailNotificationSettings).where(
                EmailNotificationSettings.user_id == owner_id
            )
        )
        if smtp_setting is None or not smtp_setting.smtp_host.strip():
            email_error = "SMTP is not configured; share the invite link directly."
        else:
            password: str | None = None
            if smtp_setting.smtp_password_encrypted:
                try:
                    enc_keys = settings.smtp_encryption_keys
                    password = decrypt_secret(
                        smtp_setting.smtp_password_encrypted,
                        enc_keys[0] if enc_keys else "",
                        fallback_keys=enc_keys[1:],
                        user_id=smtp_setting.user_id,
                    )
                except CredentialDecryptionError as exc:
                    email_error = str(exc)

            if email_error is None:
                from_email = (
                    smtp_setting.from_email.strip()
                    or smtp_setting.smtp_username.strip()
                    or current_user.email
                )
                relay = SmtpRelayConfig(
                    host=smtp_setting.smtp_host.strip(),
                    port=smtp_setting.smtp_port,
                    security=smtp_setting.smtp_security,
                    username=smtp_setting.smtp_username.strip(),
                    password=password,
                    from_email=from_email,
                    from_name=smtp_setting.from_name.strip() or "Debt & Cashflow Tracker",
                    timeout_seconds=settings.SMTP_TIMEOUT_SECONDS,
                )
                subject, text_body, html_body = render_invite_email(
                    inviter_username=current_user.username,
                    role_label=_ROLE_LABELS.get(invite.role, invite.role),
                    invite_url=invite_url,
                    expires_at_display=_as_utc(invite.expires_at).strftime("%Y-%m-%d %H:%M UTC"),
                )
                try:
                    await send_email(
                        relay,
                        to_email=normalized_email,
                        subject=subject,
                        text_body=text_body,
                        html_body=html_body,
                    )
                    email_sent = True
                except EmailDeliveryError as exc:
                    email_error = str(exc)

    base = _invite_to_response(invite, now)
    return WorkspaceInviteCreateResponse(
        **base.model_dump(),
        invite_token=raw_token,
        invite_url=invite_url,
        email_sent=email_sent,
        email_error=email_error,
    )


@router.delete("/api/users/invites/{invite_id}", response_model=MessageResponse)
def revoke_workspace_invite(
    invite_id: int,
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Revoke a pending invitation so it can no longer be accepted."""
    owner_id = get_workspace_owner_id(current_user)
    invite = db.scalar(
        select(WorkspaceInvite).where(
            WorkspaceInvite.id == invite_id,
            WorkspaceInvite.workspace_owner_id == owner_id,
        )
    )
    if invite is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found",
        )
    if invite.accepted_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Accepted invitations cannot be revoked",
        )
    if invite.revoked_at is None:
        invite.revoked_at = datetime.now(timezone.utc)
        db.add(invite)
        record_audit(
            db,
            workspace_owner_id=owner_id,
            actor_user=current_user,
            action="invite.revoked",
            entity_type="invite",
            entity_id=invite.id,
            summary=f"Revoked invite for '{invite.email}'",
        )
        db.commit()
    return MessageResponse(detail="Invitation revoked")


# ---------------------------------------------------------------------------
# Public invitation inspection & acceptance
# ---------------------------------------------------------------------------


@router.get("/api/auth/invites/{token}", response_model=WorkspaceInvitePublicResponse)
def get_public_invite(
    token: str,
    db: Session = Depends(get_db),
) -> WorkspaceInvitePublicResponse:
    """Return metadata for a valid pending invitation token."""
    invite = _get_valid_invite_or_error(db, token)
    owner = db.get(User, invite.workspace_owner_id)
    if owner is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found",
        )
    return WorkspaceInvitePublicResponse(
        email=invite.email,
        role=MemberRole(invite.role),
        workspace_owner_username=owner.username,
        expires_at=invite.expires_at,
    )


@router.post(
    "/api/auth/invites/{token}/accept",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def accept_workspace_invite(
    token: str,
    payload: WorkspaceInviteAcceptRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserResponse:
    """Accept a valid invitation, creating a member account with the invited role."""
    login_rate_limiter.check(request, settings)
    invite = _get_valid_invite_or_error(db, token)

    normalized_username = payload.username.strip()
    normalized_email = invite.email.strip().lower()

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
        role=invite.role if invite.role in (UserRole.full.value, UserRole.read_only.value) else UserRole.read_only.value,
        workspace_owner_id=invite.workspace_owner_id,
    )
    db.add(user)
    try:
        db.flush()
        invite.accepted_at = datetime.now(timezone.utc)
        invite.accepted_by_user_id = user.id
        db.add(invite)
        record_audit(
            db,
            workspace_owner_id=invite.workspace_owner_id,
            actor_user=user,
            action="invite.accepted",
            entity_type="invite",
            entity_id=invite.id,
            summary=f"Accepted {user.role} invite as '{user.username}'",
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username or email is already registered",
        ) from exc
    db.refresh(user)

    session_token = create_access_token(user.id, settings, token_version=user.token_version)
    set_session_cookie(response, request, session_token, settings)
    return UserResponse.model_validate(user)
