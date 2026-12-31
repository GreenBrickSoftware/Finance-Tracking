from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth import get_workspace_owner_id, require_owner
from app.database import get_db
from app.models import AuditLog, User
from app.schemas.audit import AuditLogListResponse, AuditLogResponse

router = APIRouter(prefix="/api/audit-logs", tags=["audit"])


def _escape_like(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("", response_model=AuditLogListResponse)
def list_audit_logs(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    action: str | None = Query(default=None, max_length=64),
    entity_type: str | None = Query(default=None, max_length=48),
    search: str | None = Query(default=None, max_length=200),
    current_user: User = Depends(require_owner),
    db: Session = Depends(get_db),
) -> AuditLogListResponse:
    """List household audit log entries for the authenticated owner's workspace."""
    owner_id = get_workspace_owner_id(current_user)
    conditions = [AuditLog.workspace_owner_id == owner_id]

    if action is not None and action.strip():
        escaped_action = _escape_like(action.strip().lower())
        conditions.append(
            func.lower(AuditLog.action).like(f"{escaped_action}%", escape="\\")
        )

    if entity_type is not None and entity_type.strip():
        conditions.append(
            func.lower(AuditLog.entity_type) == entity_type.strip().lower()
        )

    if search is not None and search.strip():
        escaped_search = _escape_like(search.strip().lower())
        pattern = f"%{escaped_search}%"
        conditions.append(
            or_(
                func.lower(AuditLog.summary).like(pattern, escape="\\"),
                func.lower(AuditLog.actor_username).like(pattern, escape="\\"),
                func.lower(AuditLog.action).like(pattern, escape="\\"),
            )
        )

    total = int(
        db.scalar(select(func.count(AuditLog.id)).where(*conditions)) or 0
    )
    rows = list(
        db.scalars(
            select(AuditLog)
            .where(*conditions)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .offset(offset)
            .limit(limit)
        )
    )
    return AuditLogListResponse(
        items=[AuditLogResponse.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
