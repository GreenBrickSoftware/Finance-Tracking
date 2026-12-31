from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth import get_current_user, get_workspace_owner_id, require_owner
from app.config import Settings, get_settings
from app.database import get_db
from app.models import (
    EmailNotificationLog,
    EmailNotificationSettings,
    InAppNotification,
    User,
    utcnow,
)
from app.schemas.common import MessageResponse
from app.schemas.notification import (
    EmailNotificationLogResponse,
    EmailNotificationRunRequest,
    EmailNotificationRunResponse,
    EmailNotificationSettingsResponse,
    EmailNotificationSettingsUpdate,
    EmailNotificationTestRequest,
    EmailNotificationTestResponse,
    InAppNotificationListResponse,
    InAppNotificationResponse,
    NotificationDeliveryStatus,
    NotificationType,
)
from app.services.audit_service import record_audit
from app.services.crypto_service import (
    CredentialDecryptionError,
    decrypt_secret,
    encrypt_secret,
)
from app.services.email_service import (
    EmailDeliveryError,
    SmtpRelayConfig,
    render_test_email,
    send_email,
)
from app.services.notification_service import (
    dump_day_list,
    resolve_effective_recipient,
    run_notifications_for_user,
    settings_model_to_response,
    sync_in_app_notifications_for_workspace,
)

router = APIRouter(prefix="/api/notifications", tags=["notifications"])

RECENT_LOG_LIMIT = 20


def _get_recent_logs(db: Session, user_id: int, limit: int = RECENT_LOG_LIMIT) -> list[EmailNotificationLog]:
    return list(
        db.scalars(
            select(EmailNotificationLog)
            .where(EmailNotificationLog.user_id == user_id)
            .order_by(EmailNotificationLog.sent_at.desc(), EmailNotificationLog.id.desc())
            .limit(limit)
        )
    )


@router.get("/settings", response_model=EmailNotificationSettingsResponse)
def get_notification_settings(
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
) -> EmailNotificationSettingsResponse:
    """Return the authenticated user's SMTP & notification preferences plus recent delivery logs."""
    setting = db.scalar(
        select(EmailNotificationSettings).where(
            EmailNotificationSettings.user_id == current_user.id
        )
    )
    recent_logs = _get_recent_logs(db, current_user.id)
    return settings_model_to_response(current_user, setting, recent_logs)


@router.put("/settings", response_model=EmailNotificationSettingsResponse)
def upsert_notification_settings(
    payload: EmailNotificationSettingsUpdate,
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
    app_settings: Settings = Depends(get_settings),
) -> EmailNotificationSettingsResponse:
    """Save or update the authenticated user's SMTP relay and alert preferences."""
    setting = db.scalar(
        select(EmailNotificationSettings).where(
            EmailNotificationSettings.user_id == current_user.id
        )
    )
    now = utcnow()

    if setting is None:
        encrypted_password: str | None = None
        if payload.smtp_password:
            enc_keys = app_settings.smtp_encryption_keys
            encrypted_password = encrypt_secret(
                payload.smtp_password,
                enc_keys[0] if enc_keys else app_settings.SECRET_KEY,
                user_id=current_user.id,
            )

        setting = EmailNotificationSettings(
            user_id=current_user.id,
            enabled=payload.enabled,
            smtp_host=payload.smtp_host,
            smtp_port=payload.smtp_port,
            smtp_security=payload.smtp_security.value,
            smtp_username=payload.smtp_username,
            smtp_password_encrypted=encrypted_password,
            from_email=payload.from_email,
            from_name=payload.from_name,
            to_email=payload.to_email,
            upcoming_enabled=payload.upcoming_enabled,
            upcoming_days=dump_day_list(payload.upcoming_days),
            low_balance_enabled=payload.low_balance_enabled,
            low_balance_days=dump_day_list(payload.low_balance_days),
            low_balance_threshold=payload.low_balance_threshold,
            missed_items_enabled=payload.missed_items_enabled,
            digest_hour_utc=payload.digest_hour_utc,
            weekly_summary_enabled=payload.weekly_summary_enabled,
            weekly_summary_day=payload.weekly_summary_day,
            created_at=now,
            updated_at=now,
        )
        db.add(setting)
    else:
        setting.enabled = payload.enabled
        setting.smtp_host = payload.smtp_host
        setting.smtp_port = payload.smtp_port
        setting.smtp_security = payload.smtp_security.value
        setting.smtp_username = payload.smtp_username
        connection_changed = (
            payload.smtp_host.strip().lower() != (setting.smtp_host or "").strip().lower()
            or int(payload.smtp_port) != int(setting.smtp_port)
            or payload.smtp_security.value != setting.smtp_security
            or payload.smtp_username != (setting.smtp_username or "")
        )
        if (
            connection_changed
            and setting.smtp_password_encrypted
            and not payload.smtp_password
            and not payload.clear_smtp_password
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Re-enter or clear the SMTP password when changing host, port, security mode, or username.",
            )
        if payload.clear_smtp_password:
            setting.smtp_password_encrypted = None
        elif payload.smtp_password:
            enc_keys = app_settings.smtp_encryption_keys
            setting.smtp_password_encrypted = encrypt_secret(
                payload.smtp_password,
                enc_keys[0] if enc_keys else app_settings.SECRET_KEY,
                user_id=current_user.id,
            )
        setting.from_email = payload.from_email
        setting.from_name = payload.from_name
        setting.to_email = payload.to_email
        setting.upcoming_enabled = payload.upcoming_enabled
        setting.upcoming_days = dump_day_list(payload.upcoming_days)
        setting.low_balance_enabled = payload.low_balance_enabled
        setting.low_balance_days = dump_day_list(payload.low_balance_days)
        setting.low_balance_threshold = payload.low_balance_threshold
        setting.missed_items_enabled = payload.missed_items_enabled
        setting.digest_hour_utc = payload.digest_hour_utc
        setting.weekly_summary_enabled = payload.weekly_summary_enabled
        setting.weekly_summary_day = payload.weekly_summary_day
        setting.updated_at = now
        db.add(setting)

    db.flush()
    record_audit(
        db,
        workspace_owner_id=get_workspace_owner_id(current_user),
        actor_user=current_user,
        action="notifications.updated",
        entity_type="notification_settings",
        entity_id=setting.id,
        summary=(
            f"Updated notification settings (enabled={bool(setting.enabled)}, "
            f"weekly_summary={bool(setting.weekly_summary_enabled)})"
        ),
    )
    db.commit()
    db.refresh(setting)
    recent_logs = _get_recent_logs(db, current_user.id)
    return settings_model_to_response(current_user, setting, recent_logs)


@router.post("/test", response_model=EmailNotificationTestResponse)
async def send_test_notification_email(
    payload: EmailNotificationTestRequest = Body(default_factory=EmailNotificationTestRequest),
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
    app_settings: Settings = Depends(get_settings),
) -> EmailNotificationTestResponse:
    """Send a test email using saved SMTP settings (or optional unsaved overrides) and log the outcome."""
    setting = db.scalar(
        select(EmailNotificationSettings).where(
            EmailNotificationSettings.user_id == current_user.id
        )
    )

    smtp_host = (
        payload.smtp_host
        if payload.smtp_host is not None
        else (setting.smtp_host if setting is not None else "")
    )
    smtp_port = (
        payload.smtp_port
        if payload.smtp_port is not None
        else (int(setting.smtp_port) if setting is not None else 587)
    )
    smtp_security = (
        payload.smtp_security.value
        if payload.smtp_security is not None
        else (setting.smtp_security if setting is not None else "starttls")
    )
    smtp_username = (
        payload.smtp_username
        if payload.smtp_username is not None
        else (setting.smtp_username if setting is not None else "")
    )
    from_email = (
        payload.from_email
        if payload.from_email is not None
        else (setting.from_email if setting is not None else "")
    )
    from_name = (
        payload.from_name
        if payload.from_name is not None and payload.from_name != ""
        else (
            setting.from_name
            if setting is not None and setting.from_name
            else "Debt & Cashflow Tracker"
        )
    )

    if payload.to_email is not None and payload.to_email != "":
        recipient = payload.to_email
    else:
        recipient = resolve_effective_recipient(current_user, setting)

    if not smtp_host.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="SMTP host is required to send a test email.",
        )
    if not from_email.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="From email address is required to send a test email.",
        )

    connection_overridden = setting is not None and (
        smtp_host.strip().lower() != (setting.smtp_host or "").strip().lower()
        or int(smtp_port) != int(setting.smtp_port)
        or smtp_security != setting.smtp_security
        or smtp_username != (setting.smtp_username or "")
    )
    if (
        connection_overridden
        and setting is not None
        and setting.smtp_password_encrypted
        and not payload.smtp_password
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Re-enter the SMTP password when testing a different host, port, security mode, or username.",
        )

    smtp_password: str | None = None
    if payload.smtp_password:
        smtp_password = payload.smtp_password
    elif setting is not None and setting.smtp_password_encrypted:
        try:
            enc_keys = app_settings.smtp_encryption_keys
            smtp_password = decrypt_secret(
                setting.smtp_password_encrypted,
                enc_keys[0] if enc_keys else "",
                fallback_keys=enc_keys[1:],
                user_id=setting.user_id,
            )
        except CredentialDecryptionError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    subject, text_body, html_body = render_test_email(
        username=current_user.username,
        relay_host=smtp_host,
        relay_port=smtp_port,
        security=smtp_security,
    )
    relay = SmtpRelayConfig(
        host=smtp_host,
        port=smtp_port,
        security=smtp_security,
        username=smtp_username,
        password=smtp_password,
        from_email=from_email,
        from_name=from_name,
        timeout_seconds=app_settings.SMTP_TIMEOUT_SECONDS,
        allow_private_hosts=app_settings.SMTP_ALLOW_PRIVATE_HOSTS,
        allowed_ports=app_settings.smtp_allowed_ports_set,
    )

    user_id = current_user.id
    setting_id = setting.id if setting is not None else None
    # Release any open SQLite read transaction before awaiting outbound SMTP I/O.
    db.rollback()

    now = utcnow()
    try:
        await send_email(
            relay,
            to_email=recipient,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
        )
        log_entry = EmailNotificationLog(
            user_id=user_id,
            notification_type=NotificationType.test.value,
            dedupe_key=None,
            subject=subject,
            recipient=recipient,
            status=NotificationDeliveryStatus.sent.value,
            error_message=None,
            sent_at=now,
        )
        db.add(log_entry)
        active_setting = db.get(EmailNotificationSettings, setting_id) if setting_id is not None else None
        if active_setting is not None:
            active_setting.last_sent_at = now
            active_setting.last_error = None
            db.add(active_setting)
        db.commit()
        db.refresh(log_entry)
        return EmailNotificationTestResponse(
            success=True,
            recipient=recipient,
            subject=subject,
            detail=f"Test email delivered to {recipient}.",
            log=EmailNotificationLogResponse.model_validate(log_entry),
        )
    except EmailDeliveryError as exc:
        err_msg = str(exc)
        log_entry = EmailNotificationLog(
            user_id=user_id,
            notification_type=NotificationType.test.value,
            dedupe_key=None,
            subject=subject,
            recipient=recipient,
            status=NotificationDeliveryStatus.failed.value,
            error_message=err_msg,
            sent_at=now,
        )
        db.add(log_entry)
        active_setting = db.get(EmailNotificationSettings, setting_id) if setting_id is not None else None
        if active_setting is not None:
            active_setting.last_error = err_msg
            db.add(active_setting)
        db.commit()
        db.refresh(log_entry)
        return EmailNotificationTestResponse(
            success=False,
            recipient=recipient,
            subject=subject,
            detail=err_msg,
            log=EmailNotificationLogResponse.model_validate(log_entry),
        )


@router.post("/run-now", response_model=EmailNotificationRunResponse)
async def run_notifications_now(
    payload: EmailNotificationRunRequest = Body(default_factory=EmailNotificationRunRequest),
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
    app_settings: Settings = Depends(get_settings),
) -> EmailNotificationRunResponse:
    """Evaluate alerts for the current user; dry_run=true previews without sending."""
    setting = db.scalar(
        select(EmailNotificationSettings).where(
            EmailNotificationSettings.user_id == current_user.id
        )
    )
    try:
        return await run_notifications_for_user(
            db,
            current_user,
            setting,
            app_settings,
            dry_run=payload.dry_run,
            as_of_date=payload.as_of_date,
            include_weekly_summary=payload.include_weekly_summary,
        )
    except EmailDeliveryError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.delete("/settings", response_model=MessageResponse)
def reset_notification_settings(
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Remove/reset the authenticated user's SMTP relay configuration."""
    setting = db.scalar(
        select(EmailNotificationSettings).where(
            EmailNotificationSettings.user_id == current_user.id
        )
    )
    if setting is not None:
        setting_id = setting.id
        db.delete(setting)
        record_audit(
            db,
            workspace_owner_id=get_workspace_owner_id(current_user),
            actor_user=current_user,
            action="notifications.deleted",
            entity_type="notification_settings",
            entity_id=setting_id,
            summary="Reset email notification settings",
        )
        db.commit()
    return MessageResponse(detail="Email notification settings reset")


# ---------------------------------------------------------------------------
# In-App Notification Center (all authenticated workspace members)
# ---------------------------------------------------------------------------


def _build_in_app_list_response(
    db: Session,
    workspace_owner_id: int,
    *,
    unread_only: bool = False,
    limit: int = 50,
) -> InAppNotificationListResponse:
    total = int(
        db.scalar(
            select(func.count(InAppNotification.id)).where(
                InAppNotification.workspace_owner_id == workspace_owner_id,
                InAppNotification.is_dismissed.is_(False),
            )
        )
        or 0
    )
    unread_count = int(
        db.scalar(
            select(func.count(InAppNotification.id)).where(
                InAppNotification.workspace_owner_id == workspace_owner_id,
                InAppNotification.is_dismissed.is_(False),
                InAppNotification.is_read.is_(False),
            )
        )
        or 0
    )
    stmt = select(InAppNotification).where(
        InAppNotification.workspace_owner_id == workspace_owner_id,
        InAppNotification.is_dismissed.is_(False),
    )
    if unread_only:
        stmt = stmt.where(InAppNotification.is_read.is_(False))
    stmt = stmt.order_by(
        InAppNotification.created_at.desc(),
        InAppNotification.id.desc(),
    ).limit(limit)
    rows = list(db.scalars(stmt))
    return InAppNotificationListResponse(
        items=[InAppNotificationResponse.model_validate(row) for row in rows],
        unread_count=unread_count,
        total=total,
    )


@router.get("/in-app", response_model=InAppNotificationListResponse)
def list_in_app_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InAppNotificationListResponse:
    """List in-app notifications for the authenticated user's household workspace."""
    owner_id = get_workspace_owner_id(current_user)
    return _build_in_app_list_response(db, owner_id, unread_only=unread_only, limit=limit)


@router.post("/in-app/refresh", response_model=InAppNotificationListResponse)
def refresh_in_app_notifications(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InAppNotificationListResponse:
    """Evaluate household alerts and upsert deduplicated in-app notifications."""
    owner_id = get_workspace_owner_id(current_user)
    owner_user = current_user if current_user.id == owner_id else db.get(User, owner_id)
    if owner_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace owner not found",
        )
    sync_in_app_notifications_for_workspace(db, owner_user)
    return _build_in_app_list_response(db, owner_id)


@router.post("/in-app/read-all", response_model=MessageResponse)
def mark_all_in_app_notifications_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Mark all unread in-app notifications for the workspace as read."""
    owner_id = get_workspace_owner_id(current_user)
    now = utcnow()
    db.execute(
        update(InAppNotification)
        .where(
            InAppNotification.workspace_owner_id == owner_id,
            InAppNotification.is_dismissed.is_(False),
            InAppNotification.is_read.is_(False),
        )
        .values(is_read=True, read_at=now)
    )
    db.commit()
    return MessageResponse(detail="All notifications marked as read")


@router.post("/in-app/{notification_id}/read", response_model=InAppNotificationResponse)
def mark_in_app_notification_read(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InAppNotificationResponse:
    """Mark a single in-app notification as read."""
    owner_id = get_workspace_owner_id(current_user)
    row = db.scalar(
        select(InAppNotification).where(
            InAppNotification.id == notification_id,
            InAppNotification.workspace_owner_id == owner_id,
            InAppNotification.is_dismissed.is_(False),
        )
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found",
        )
    if not row.is_read:
        row.is_read = True
        row.read_at = utcnow()
        db.add(row)
        db.commit()
        db.refresh(row)
    return InAppNotificationResponse.model_validate(row)


@router.delete("/in-app/{notification_id}", response_model=MessageResponse)
def dismiss_in_app_notification(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Soft-dismiss a single in-app notification so it does not reappear on refresh."""
    owner_id = get_workspace_owner_id(current_user)
    row = db.scalar(
        select(InAppNotification).where(
            InAppNotification.id == notification_id,
            InAppNotification.workspace_owner_id == owner_id,
            InAppNotification.is_dismissed.is_(False),
        )
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found",
        )
    now = utcnow()
    row.is_dismissed = True
    row.is_read = True
    if row.read_at is None:
        row.read_at = now
    db.add(row)
    db.commit()
    return MessageResponse(detail="Notification dismissed")
