from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator


def normalize_assistant_base_url(value: str | None) -> str:
    """Validate and canonicalize an OpenAI-compatible HTTP(S) base URL."""
    if value is None:
        return ""
    if "\r" in value or "\n" in value or "\x00" in value:
        raise ValueError("Base URL cannot contain CR, LF, or null characters")
    cleaned = value.strip()
    if not cleaned:
        return ""
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("Base URL cannot contain whitespace")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("Base URL must use http or https scheme")
    if not parsed.netloc or not parsed.hostname:
        raise ValueError("Base URL must include a valid hostname")
    if parsed.username or parsed.password:
        raise ValueError("Base URL must not embed credentials; provide api_key separately")
    if parsed.query or parsed.fragment:
        raise ValueError("Base URL must not include query parameters or fragments")

    normalized_path = parsed.path.rstrip("/")
    return f"{scheme}://{parsed.netloc}{normalized_path}"


def _clean_single_line_field(value: str | None, field_name: str) -> str:
    if value is None:
        return ""
    if "\r" in value or "\n" in value or "\x00" in value:
        raise ValueError(f"{field_name} cannot contain CR, LF, or null characters")
    return value.strip()


class AssistantChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=2000)

    @field_validator("content")
    @classmethod
    def validate_content_not_blank(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Message content cannot be blank")
        return cleaned


class AiAssistantSettingsResponse(BaseModel):
    configured: bool = False
    enabled: bool = False
    provider_name: str = "OpenClaw"
    base_url: str = ""
    model: str = ""
    has_api_key: bool = False
    allow_member_access: bool = True
    system_instructions: str = Field(default="", max_length=2000)
    updated_at: datetime | None = None


class AiAssistantSettingsUpdate(BaseModel):
    enabled: bool = False
    provider_name: str = Field(default="OpenClaw", max_length=64)
    base_url: str = Field(default="", max_length=500)
    model: str = Field(default="", max_length=150)
    api_key: str | None = Field(default=None, max_length=512)
    clear_api_key: bool = False
    allow_member_access: bool = True
    system_instructions: str = Field(default="", max_length=2000)

    @field_validator("provider_name")
    @classmethod
    def validate_provider_name(cls, v: str) -> str:
        cleaned = _clean_single_line_field(v, "provider_name")
        return cleaned or "OpenClaw"

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, v: str) -> str:
        return normalize_assistant_base_url(v)

    @field_validator("model")
    @classmethod
    def validate_model(cls, v: str) -> str:
        return _clean_single_line_field(v, "model")

    @field_validator("api_key")
    @classmethod
    def validate_api_key(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if "\r" in v or "\n" in v or "\x00" in v:
            raise ValueError("API key cannot contain CR, LF, or null characters")
        cleaned = v.strip()
        return cleaned if cleaned else None

    @field_validator("system_instructions")
    @classmethod
    def validate_system_instructions(cls, v: str) -> str:
        if "\x00" in v:
            raise ValueError("system_instructions cannot contain null characters")
        return v.replace("\r\n", "\n").replace("\r", "\n").strip()

    @model_validator(mode="after")
    def validate_enabled_requirements(self) -> "AiAssistantSettingsUpdate":
        if self.enabled:
            if not self.base_url:
                raise ValueError("base_url is required when AI assistant is enabled")
            if not self.model:
                raise ValueError("model is required when AI assistant is enabled")
        return self


class AiAssistantStatusResponse(BaseModel):
    enabled: bool = False
    available: bool = False
    provider_name: str = "OpenClaw"
    model: str = ""


class AssistantAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    history: list[AssistantChatMessage] = Field(default_factory=list, max_length=6)

    @field_validator("question")
    @classmethod
    def validate_question_not_blank(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Question cannot be blank")
        return cleaned


class AssistantAskResponse(BaseModel):
    answer: str
    provider_name: str
    model: str
    generated_at: datetime
