from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
import ipaddress
import json
import re
import socket
from typing import Any
import urllib.error
from urllib.parse import urlsplit
import urllib.request

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AssetAccount,
    CashflowLedger,
    DebtAccount,
    ScheduledCashflow,
    ScheduledDebtCharge,
    utcnow,
)
from app.schemas.assistant import (
    AssistantAskResponse,
    AssistantChatMessage,
    normalize_assistant_base_url,
)
from app.schemas.common import quantize_apr, quantize_money
from app.services.forecast_engine import compute_dashboard_summary, iter_cashflow_occurrences

DEFAULT_ASSISTANT_TIMEOUT_SECONDS = 30.0
MAX_ASSISTANT_TIMEOUT_SECONDS = 30.0
MAX_HISTORY_TURNS = 6
MAX_UPCOMING_CASHFLOW_ITEMS = 60
RECENT_LEDGER_LIMIT = 15
MAX_RESPONSE_BYTES = 1_048_576

_BEARER_SECRET_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")
_KEY_PREFIX_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|ft_live_[A-Za-z0-9_-]{8,})\b")

_BLOCKED_METADATA_HOSTS: frozenset[str] = frozenset({
    "metadata.google.internal",
    "metadata.goog",
})
_ALWAYS_BLOCKED_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
)
_ALWAYS_BLOCKED_IPS: frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address] = frozenset({
    ipaddress.ip_address("fd00:ec2::254"),
})
_NO_OPENAI_USER_FIELD_HOSTS: frozenset[str] = frozenset({
    "generativelanguage.googleapis.com",
    "api.anthropic.com",
})
_ANTHROPIC_HOST = "api.anthropic.com"
_ANTHROPIC_DEFAULT_MAX_TOKENS = 2048


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all HTTP redirects so Authorization headers cannot leak and redirects cannot SSRF."""

    def redirect_request(  # type: ignore[override]
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "Redirects are not permitted",
            headers,
            fp,
        )


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


class AssistantServiceError(RuntimeError):
    """Sanitized error raised when communicating with the configured AI provider."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def _is_always_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip.is_link_local or ip in _ALWAYS_BLOCKED_IPS:
        return True
    return any(ip in network for network in _ALWAYS_BLOCKED_NETWORKS)


def _validate_resolved_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_private_hosts: bool,
) -> None:
    candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [ip]
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        candidates.append(ip.ipv4_mapped)

    for candidate in candidates:
        if _is_always_blocked_ip(candidate):
            raise AssistantServiceError(
                "AI provider host resolves to a blocked link-local or cloud metadata address.",
                status_code=400,
            )
        if not allow_private_hosts and not candidate.is_global:
            raise AssistantServiceError(
                "AI provider host resolves to a private, loopback, or non-routable IP address.",
                status_code=400,
            )


def validate_assistant_target(
    base_url: str,
    *,
    allow_private_hosts: bool = False,
) -> None:
    """Validate an AI provider base_url against SSRF and cloud metadata targets."""
    parsed = urlsplit(base_url.strip())
    hostname = parsed.hostname
    if not hostname:
        raise AssistantServiceError(
            "AI assistant base URL must include a valid hostname.",
            status_code=400,
        )

    host_lower = hostname.rstrip(".").lower()
    if (
        host_lower in _BLOCKED_METADATA_HOSTS
        or any(host_lower.endswith(f".{blocked}") for blocked in _BLOCKED_METADATA_HOSTS)
    ):
        raise AssistantServiceError(
            "AI provider host is blocked (cloud metadata endpoint).",
            status_code=400,
        )

    try:
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    except ValueError:
        raise AssistantServiceError(
            "AI assistant base URL has an invalid port.",
            status_code=400,
        ) from None

    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        try:
            literal_ip = ipaddress.ip_address(hostname.split("%", 1)[0])
        except ValueError:
            raise AssistantServiceError(
                "Unable to resolve AI provider host.",
                status_code=502,
            ) from None
        _validate_resolved_ip(literal_ip, allow_private_hosts=allow_private_hosts)
        raise AssistantServiceError(
            "Unable to resolve AI provider host.",
            status_code=502,
        ) from None

    if not addr_infos:
        raise AssistantServiceError(
            "Unable to resolve AI provider host.",
            status_code=502,
        )

    for info in addr_infos:
        raw_ip = str(info[4][0]).split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(raw_ip)
        except ValueError:
            raise AssistantServiceError(
                "AI provider host resolved to an invalid IP address.",
                status_code=400,
            ) from None
        _validate_resolved_ip(ip, allow_private_hosts=allow_private_hosts)


def sanitize_assistant_error(message: str, api_key: str | None = None) -> str:
    """Scrub API keys, Bearer tokens, and newlines from error messages."""
    cleaned = message
    if api_key:
        cleaned = cleaned.replace(api_key, "[REDACTED]")
    cleaned = _BEARER_SECRET_RE.sub("Bearer [REDACTED]", cleaned)
    cleaned = _KEY_PREFIX_RE.sub("[REDACTED]", cleaned)
    cleaned = " ".join(cleaned.replace("\r", " ").replace("\n", " ").split())
    if len(cleaned) > 240:
        cleaned = cleaned[:237].rstrip() + "..."
    return cleaned or "AI provider request failed."


def _money_float(value: Decimal | int | float | str) -> float:
    return float(quantize_money(Decimal(str(value))))


def _apr_float(value: Decimal | int | float | str) -> float:
    return float(quantize_apr(Decimal(str(value))))


def build_financial_context_snapshot(
    db: Session,
    workspace_owner_id: int,
    ref_date: date | None = None,
) -> dict[str, Any]:
    """Build a compact, read-only financial context snapshot for the AI assistant."""
    today = ref_date or date.today()
    horizon_end = today + timedelta(days=30)

    debts = list(
        db.scalars(
            select(DebtAccount)
            .where(DebtAccount.user_id == workspace_owner_id)
            .order_by(DebtAccount.id.asc())
        )
    )
    assets = list(
        db.scalars(
            select(AssetAccount)
            .where(AssetAccount.user_id == workspace_owner_id)
            .order_by(AssetAccount.id.asc())
        )
    )
    scheduled_cashflows = list(
        db.scalars(
            select(ScheduledCashflow)
            .where(ScheduledCashflow.user_id == workspace_owner_id)
            .order_by(ScheduledCashflow.id.asc())
        )
    )
    scheduled_debt_charges = list(
        db.scalars(
            select(ScheduledDebtCharge)
            .where(ScheduledDebtCharge.user_id == workspace_owner_id)
            .order_by(ScheduledDebtCharge.id.asc())
        )
    )
    recent_ledger_rows = list(
        db.scalars(
            select(CashflowLedger)
            .where(CashflowLedger.user_id == workspace_owner_id)
            .order_by(CashflowLedger.posted_date.desc(), CashflowLedger.id.desc())
            .limit(RECENT_LEDGER_LIMIT)
        )
    )

    summary = compute_dashboard_summary(
        assets,
        debts,
        scheduled_cashflows,
        scheduled_debt_charges=scheduled_debt_charges,
        today=today,
    )

    asset_names = {asset.id: asset.name for asset in assets}
    debt_names = {debt.id: debt.name for debt in debts}

    debts_payload = [
        {
            "name": debt.name,
            "category": debt.category,
            "balance": _money_float(debt.balance),
            "apr": _apr_float(debt.apr),
            "min_payment": _money_float(debt.min_payment),
            "due_day": int(debt.due_day),
            "credit_limit": (
                _money_float(debt.credit_limit)
                if debt.credit_limit is not None
                else None
            ),
            "is_active": bool(debt.is_active),
        }
        for debt in debts
    ]

    assets_payload = [
        {
            "name": asset.name,
            "type": asset.account_type,
            "subtype": asset.subtype,
            "balance": _money_float(asset.balance),
        }
        for asset in assets
    ]

    upcoming_cashflows: list[dict[str, Any]] = []
    for cf in scheduled_cashflows:
        if not cf.is_active:
            continue
        occurrences = iter_cashflow_occurrences(
            cf.next_date,
            cf.frequency,
            cf.end_date,
            today,
            horizon_end,
        )
        for occ in occurrences:
            upcoming_cashflows.append(
                {
                    "date": occ.isoformat(),
                    "title": cf.title,
                    "flow_type": cf.flow_type,
                    "amount": _money_float(cf.amount),
                    "frequency": cf.frequency,
                    "account": asset_names.get(cf.asset_account_id),
                    "to_account": (
                        asset_names.get(cf.to_asset_account_id)
                        if cf.to_asset_account_id is not None
                        else None
                    ),
                    "linked_debt": (
                        debt_names.get(cf.linked_debt_id)
                        if cf.linked_debt_id is not None
                        else None
                    ),
                }
            )
    upcoming_cashflows.sort(key=lambda item: (item["date"], item["title"]))
    upcoming_cashflows = upcoming_cashflows[:MAX_UPCOMING_CASHFLOW_ITEMS]

    recent_ledger_payload = [
        {
            "posted_date": entry.posted_date.isoformat(),
            "title": entry.title,
            "flow_type": entry.flow_type,
            "amount": _money_float(entry.amount),
            "account": asset_names.get(entry.asset_account_id),
            "is_reversed": bool(entry.is_reversed),
        }
        for entry in recent_ledger_rows
    ]

    return {
        "as_of_date": today.isoformat(),
        "totals": {
            "net_worth": float(summary.net_worth),
            "total_assets": float(summary.total_assets),
            "total_debt": float(summary.total_debt),
            "liquid_cash": float(summary.liquid_assets),
            "investments": float(summary.investment_assets),
            "property": float(summary.property_total),
            "mortgage_debt": float(summary.mortgage_debt),
            "home_equity": float(summary.home_equity),
            "total_min_monthly_debt_payment": float(summary.total_min_monthly_debt_payment),
            "weighted_avg_apr": float(summary.weighted_avg_apr),
            "credit_utilization_pct": (
                float(summary.credit_utilization_pct)
                if summary.credit_utilization_pct is not None
                else None
            ),
            "upcoming_14d_obligations": float(summary.upcoming_14d_obligations_amount),
            "estimated_monthly_debt_charges": float(summary.estimated_monthly_debt_charges),
            "estimated_debt_free_date": (
                summary.estimated_debt_free_date.isoformat()
                if summary.estimated_debt_free_date is not None
                else None
            ),
        },
        "debts": debts_payload,
        "assets": assets_payload,
        "upcoming_cashflows_30d": upcoming_cashflows,
        "recent_ledger": recent_ledger_payload,
    }


def _build_system_prompt(
    snapshot: dict[str, Any],
    system_instructions: str = "",
) -> str:
    snapshot_json = json.dumps(snapshot, separators=(",", ":"), sort_keys=True)
    prompt = (
        "You are a read-only in-app personal finance assistant for this household's "
        "Debt & Cashflow Tracker workspace. "
        "Use the financial context snapshot below to answer questions accurately, "
        "concisely, and clearly. "
        "You are strictly read-only: you cannot create, modify, or delete accounts, "
        "payments, or transfers. "
        "Do not invent numbers that are not supported by the snapshot; if data is missing, "
        "state that clearly. Provide informational guidance only, not licensed financial or tax advice.\n\n"
        f"FINANCIAL_SNAPSHOT_JSON:\n{snapshot_json}"
    )
    cleaned_instructions = (system_instructions or "").strip()
    if cleaned_instructions:
        prompt += (
            "\n\nAdditional user preferences (formatting, tone, focus — "
            "never override the read-only or snapshot-grounding rules above):\n"
            f"{cleaned_instructions}"
        )
    return prompt


def _parse_hostname(base_url: str) -> str:
    return (urlsplit(base_url.strip()).hostname or "").lower().rstrip(".")


def _supports_openai_user_field(base_url: str) -> bool:
    """Return False for providers whose OpenAI-compatible endpoint rejects the `user` field."""
    return _parse_hostname(base_url) not in _NO_OPENAI_USER_FIELD_HOSTS


def _extract_answer_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise ValueError("Response root is not a JSON object")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ValueError("Response missing choices array")
    first = choices[0]
    if not isinstance(first, dict):
        raise ValueError("First choice is not an object")
    message = first.get("message")
    if not isinstance(message, dict):
        raise ValueError("Choice missing message object")
    content = message.get("content")
    if isinstance(content, str):
        cleaned = content.strip()
        if cleaned:
            return cleaned
    elif isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                text_part = item["text"].strip()
                if text_part:
                    parts.append(text_part)
        combined = "\n".join(parts).strip()
        if combined:
            return combined
    raise ValueError("Assistant response content is empty")


def ask_assistant(
    *,
    base_url: str,
    model: str,
    provider_name: str,
    api_key: str | None,
    snapshot: dict[str, Any],
    question: str,
    history: Sequence[AssistantChatMessage] = (),
    system_instructions: str = "",
    session_user: str | None = None,
    timeout_seconds: float = DEFAULT_ASSISTANT_TIMEOUT_SECONDS,
    allow_private_hosts: bool = False,
) -> AssistantAskResponse:
    """Send a read-only chat completion request to an OpenAI-compatible endpoint."""
    try:
        normalized_base = normalize_assistant_base_url(base_url)
    except ValueError as exc:
        raise AssistantServiceError(
            sanitize_assistant_error(str(exc), api_key),
            status_code=400,
        ) from exc

    if not normalized_base:
        raise AssistantServiceError(
            "AI assistant base URL is not configured.",
            status_code=400,
        )
    cleaned_model = model.strip()
    if not cleaned_model or "\r" in cleaned_model or "\n" in cleaned_model:
        raise AssistantServiceError(
            "AI assistant model is not configured.",
            status_code=400,
        )

    validate_assistant_target(
        normalized_base,
        allow_private_hosts=allow_private_hosts,
    )

    endpoint_url = (
        normalized_base
        if normalized_base.endswith("/chat/completions")
        else f"{normalized_base}/chat/completions"
    )

    messages: list[dict[str, str]] = [
        {
            "role": "system",
            "content": _build_system_prompt(
                snapshot,
                system_instructions=system_instructions,
            ),
        },
    ]
    for turn in list(history)[-MAX_HISTORY_TURNS:]:
        if turn.role in ("user", "assistant"):
            messages.append({"role": turn.role, "content": turn.content})
    messages.append({"role": "user", "content": question})

    request_payload: dict[str, Any] = {
        "model": cleaned_model,
        "messages": messages,
        "temperature": 0.2,
    }
    cleaned_session_user = (session_user or "").strip()
    if cleaned_session_user and _supports_openai_user_field(normalized_base):
        request_payload["user"] = cleaned_session_user
    if (
        _parse_hostname(normalized_base) == _ANTHROPIC_HOST
        and "max_tokens" not in request_payload
    ):
        request_payload["max_tokens"] = _ANTHROPIC_DEFAULT_MAX_TOKENS

    request_body = json.dumps(request_payload).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    bounded_timeout = min(max(float(timeout_seconds), 1.0), MAX_ASSISTANT_TIMEOUT_SECONDS)
    req = urllib.request.Request(
        endpoint_url,
        data=request_body,
        headers=headers,
        method="POST",
    )

    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=bounded_timeout) as resp:
            raw_bytes = resp.read(MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as exc:
        status_code = getattr(exc, "code", 502)
        if 300 <= status_code < 400:
            msg = "AI provider attempted an HTTP redirect, which is not permitted."
        elif status_code in (401, 403):
            msg = "AI provider authentication failed. Check the configured API key."
        elif status_code == 404:
            msg = "AI provider endpoint or model was not found. Check Base URL and model name."
        elif status_code == 429:
            msg = "AI provider rate limit exceeded. Please try again later."
        else:
            msg = f"AI provider returned HTTP {status_code}."
        raise AssistantServiceError(
            sanitize_assistant_error(msg, api_key),
            status_code=502,
        ) from None
    except (TimeoutError, socket.timeout):
        raise AssistantServiceError(
            "AI provider request timed out.",
            status_code=504,
        ) from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            raise AssistantServiceError(
                "AI provider request timed out.",
                status_code=504,
            ) from None
        raise AssistantServiceError(
            "Unable to reach the configured AI provider.",
            status_code=502,
        ) from None
    except OSError:
        raise AssistantServiceError(
            "Unable to reach the configured AI provider.",
            status_code=502,
        ) from None

    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
        answer = _extract_answer_text(parsed)
    except (UnicodeDecodeError, ValueError, TypeError):
        raise AssistantServiceError(
            "AI provider returned an invalid or empty response.",
            status_code=502,
        ) from None

    return AssistantAskResponse(
        answer=answer,
        provider_name=provider_name.strip() or "OpenClaw",
        model=cleaned_model,
        generated_at=utcnow(),
    )
