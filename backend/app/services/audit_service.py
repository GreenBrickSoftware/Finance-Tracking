from sqlalchemy.orm import Session

from app.models import AuditLog, User, utcnow


def _clean_single_line(value: str, max_length: int) -> str:
    cleaned = " ".join(value.replace("\r", " ").replace("\n", " ").split())
    if len(cleaned) > max_length:
        return cleaned[: max_length - 3].rstrip() + "..."
    return cleaned


def record_audit(
    db: Session,
    *,
    workspace_owner_id: int,
    actor_user: User | None,
    action: str,
    entity_type: str,
    summary: str,
    entity_id: int | None = None,
    actor_username: str | None = None,
) -> AuditLog:
    """Stage an AuditLog entry on the active SQLAlchemy session (caller commits atomically)."""
    resolved_username = (
        actor_user.username
        if actor_user is not None and actor_user.username
        else (actor_username or "system")
    )
    entry = AuditLog(
        workspace_owner_id=workspace_owner_id,
        actor_user_id=actor_user.id if actor_user is not None else None,
        actor_username=_clean_single_line(resolved_username, 100) or "system",
        action=_clean_single_line(action, 64),
        entity_type=_clean_single_line(entity_type, 48),
        entity_id=entity_id,
        summary=_clean_single_line(summary, 500),
        created_at=utcnow(),
    )
    db.add(entry)
    return entry
