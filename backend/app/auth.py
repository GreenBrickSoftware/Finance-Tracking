from collections import defaultdict, deque
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import secrets
import threading
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, Response, status
import jwt
from jwt.exceptions import InvalidTokenError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import get_db
from app.models import User
from app.schemas import UserRole

_password_hasher = PasswordHasher()
# Precomputed Argon2id hash with identical parameters for constant-time login failure paths.
DUMMY_PASSWORD_HASH: str = _password_hasher.hash(secrets.token_urlsafe(32))


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def create_access_token(user_id: int, settings: Settings, token_version: int = 1) -> str:
    """Create a signed JWT session token bound to the user's token_version."""
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": str(user_id),
        "type": "access",
        "tv": int(token_version),
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token_claims(token: str, settings: Settings) -> tuple[int, int] | None:
    """Decode JWT claims returning (user_id, token_version) or None."""
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["sub", "exp", "iat"]},
        )
    except InvalidTokenError:
        return None

    if payload.get("type") != "access":
        return None

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.isdigit():
        return None

    raw_tv = payload.get("tv", 1)
    if not isinstance(raw_tv, int) or isinstance(raw_tv, bool) or raw_tv < 1:
        return None
    return int(sub), raw_tv


def decode_access_token(token: str, settings: Settings) -> int | None:
    """Decode and validate a JWT session token, returning user_id or None."""
    claims = decode_access_token_claims(token, settings)
    return claims[0] if claims is not None else None


def _parse_ip(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def _is_trusted_proxy(peer_host: str, trusted_entries: list[str]) -> bool:
    if not trusted_entries:
        return False
    if "*" in trusted_entries:
        return True
    try:
        peer_ip = ipaddress.ip_address(peer_host)
    except ValueError:
        return False
    for entry in trusted_entries:
        try:
            if "/" in entry:
                if peer_ip in ipaddress.ip_network(entry, strict=False):
                    return True
            elif peer_ip == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False


def get_client_ip(request: Request, app_settings: Settings | None = None) -> str:
    """Resolve client IP, trusting proxy headers only from configured trusted proxies."""
    peer_host = request.client.host if request.client else "unknown"
    active_settings = app_settings or get_settings()
    if not _is_trusted_proxy(peer_host, active_settings.trusted_proxy_cidrs):
        return peer_host

    cf_connecting_ip = request.headers.get("cf-connecting-ip")
    if cf_connecting_ip:
        parsed = _parse_ip(cf_connecting_ip)
        if parsed is not None:
            return parsed

    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        first_ip = _parse_ip(forwarded_for.split(",")[0])
        if first_ip is not None:
            return first_ip

    return peer_host


def is_secure_request(request: Request) -> bool:
    """Determine if the incoming request arrived over HTTPS, including reverse proxies and Cloudflare."""
    forwarded_proto = request.headers.get("x-forwarded-proto")
    if forwarded_proto:
        first_proto = forwarded_proto.split(",")[0].strip().lower()
        if first_proto == "https":
            return True
        if first_proto == "http":
            return False

    cf_visitor = request.headers.get("cf-visitor")
    if cf_visitor:
        try:
            visitor_data = json.loads(cf_visitor)
            if isinstance(visitor_data, dict):
                scheme = str(visitor_data.get("scheme", "")).strip().lower()
                if scheme == "https":
                    return True
                if scheme == "http":
                    return False
        except (ValueError, TypeError):
            pass

    return request.url.scheme.lower() == "https"


def set_session_cookie(
    response: Response,
    request: Request,
    token: str,
    settings: Settings,
) -> None:
    """Attach an HTTP-only, proxy-aware session cookie to the response."""
    response.set_cookie(
        key=settings.COOKIE_NAME,
        value=token,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_secure_request(request),
    )


def clear_session_cookie(
    response: Response,
    request: Request,
    settings: Settings,
) -> None:
    """Clear the HTTP-only session cookie from the client."""
    response.delete_cookie(
        key=settings.COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_secure_request(request),
    )


class LoginRateLimiter:
    """Bounded, thread-safe in-memory sliding-window rate limiter for login protection."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _client_key(self, request: Request, settings: Settings | None = None) -> str:
        return get_client_ip(request, settings)

    def _prune(self, bucket: deque[float], window_seconds: int, now: float) -> None:
        cutoff = now - window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()

    def _prune_stale_keys(self, window_seconds: int, now: float, max_keys: int) -> None:
        stale = [
            key for key, bucket in self._failures.items()
            if not bucket or bucket[-1] < now - window_seconds
        ]
        for key in stale:
            self._failures.pop(key, None)
        if len(self._failures) >= max_keys:
            overflow = len(self._failures) - max_keys + 1
            oldest = sorted(
                self._failures.items(),
                key=lambda item: item[1][-1] if item[1] else 0.0,
            )[:overflow]
            for key, _ in oldest:
                self._failures.pop(key, None)

    def check(self, request: Request, settings: Settings) -> None:
        key = self._client_key(request, settings)
        now = time.monotonic()
        with self._lock:
            bucket = self._failures.get(key)
            if bucket is None:
                return
            self._prune(bucket, settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS, now)
            if not bucket:
                self._failures.pop(key, None)
                return
            if len(bucket) >= settings.LOGIN_RATE_LIMIT_ATTEMPTS:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many failed login attempts. Please try again later.",
                )

    def record_failure(self, request: Request, settings: Settings) -> None:
        key = self._client_key(request, settings)
        now = time.monotonic()
        with self._lock:
            if key not in self._failures and len(self._failures) >= settings.LOGIN_RATE_LIMIT_MAX_KEYS:
                self._prune_stale_keys(
                    settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS,
                    now,
                    settings.LOGIN_RATE_LIMIT_MAX_KEYS,
                )
            bucket = self._failures[key]
            self._prune(bucket, settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS, now)
            bucket.append(now)

    def clear_failures(self, request: Request, settings: Settings | None = None) -> None:
        key = self._client_key(request, settings)
        with self._lock:
            self._failures.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()


class SlidingWindowRateLimiter:
    """Bounded, thread-safe in-memory sliding-window rate limiter supporting arbitrary keys."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, bucket: deque[float], window_seconds: int, now: float) -> None:
        cutoff = now - window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()

    def _prune_stale_keys(self, window_seconds: int, now: float, max_keys: int) -> None:
        stale = [
            key
            for key, bucket in self._events.items()
            if not bucket or bucket[-1] < now - window_seconds
        ]
        for key in stale:
            self._events.pop(key, None)
        if len(self._events) >= max_keys:
            overflow = len(self._events) - max_keys + 1
            oldest = sorted(
                self._events.items(),
                key=lambda item: item[1][-1] if item[1] else 0.0,
            )[:overflow]
            for key, _ in oldest:
                self._events.pop(key, None)

    def check(
        self,
        keys: Iterable[str],
        *,
        max_attempts: int,
        window_seconds: int,
        detail: str,
    ) -> None:
        now = time.monotonic()
        with self._lock:
            for key in keys:
                bucket = self._events.get(key)
                if bucket is None:
                    continue
                self._prune(bucket, window_seconds, now)
                if not bucket:
                    self._events.pop(key, None)
                    continue
                if len(bucket) >= max_attempts:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=detail,
                    )

    def record(
        self,
        keys: Iterable[str],
        *,
        window_seconds: int,
        max_keys: int,
    ) -> None:
        now = time.monotonic()
        with self._lock:
            for key in keys:
                if key not in self._events and len(self._events) >= max_keys:
                    self._prune_stale_keys(window_seconds, now, max_keys)
                bucket = self._events[key]
                self._prune(bucket, window_seconds, now)
                bucket.append(now)

    def clear(self, keys: Iterable[str]) -> None:
        with self._lock:
            for key in keys:
                self._events.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


login_rate_limiter = LoginRateLimiter()
register_rate_limiter = SlidingWindowRateLimiter()
password_change_rate_limiter = SlidingWindowRateLimiter()


def reset_all_rate_limiters() -> None:
    """Clear all in-memory authentication rate limiters (primarily for tests)."""
    login_rate_limiter.reset()
    register_rate_limiter.reset()
    password_change_rate_limiter.reset()


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    """Authenticate request via HTTP-only JWT cookie and enforce user_id isolation."""
    token = request.cookies.get(settings.COOKIE_NAME)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    claims = decode_access_token_claims(token, settings)
    if claims is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )
    user_id, token_version = claims

    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    if int(user.token_version or 1) != token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been revoked",
        )
    return user


def get_workspace_owner_id(user: User) -> int:
    """Return the workspace owner's user ID for shared household data scoping."""
    return user.workspace_owner_id if user.workspace_owner_id is not None else user.id


def require_roles(*allowed_roles: UserRole):
    """Build a FastAPI dependency requiring the authenticated user to hold one of the given roles."""
    allowed_values = frozenset(role.value for role in allowed_roles)

    def _dependency(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_values:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions for this action",
            )
        return current_user

    return _dependency


require_owner = require_roles(UserRole.owner)
require_writer = require_roles(UserRole.owner, UserRole.full)
