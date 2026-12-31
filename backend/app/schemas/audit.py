from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_owner_id: int
    actor_user_id: int | None = None
    actor_username: str
    action: str
    entity_type: str
    entity_id: int | None = None
    summary: str
    created_at: datetime


class AuditLogListResponse(BaseModel):
    items: list[AuditLogResponse] = Field(default_factory=list)
    total: int
    limit: int
    offset: int
