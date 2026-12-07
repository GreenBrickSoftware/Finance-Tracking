# Auth & Security

## Password Storage

- Passwords are hashed with **Argon2id** (`argon2-cffi`). Plaintext passwords are never stored or returned in API responses.
- Minimum password length is 8 characters (whitespace-only passwords rejected).

## Session Cookies, Cloudflare & Reverse Proxy Support

- Sessions use signed **HS256 JWTs** (`PyJWT`) stored in an HTTP-only cookie (`COOKIE_NAME`, default `finance_session`).
- Cookie attributes: `HttpOnly=True`, `SameSite=Lax`, `Path=/`, and `Secure=True` whenever the request arrives over HTTPS, includes `X-Forwarded-Proto: https` (supports comma-separated proxy chains), or includes Cloudflare's `CF-Visitor: {"scheme":"https"}` header.
- Uvicorn starts with `--proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-*}"`.
- No application-level HTTPS redirect middleware is enabled, preventing redirect loops when TLS terminates at Cloudflare Tunnel, Cloudflare Proxy, Nginx, Caddy, or Traefik.
- Baseline response hardening headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`) are attached to all HTTP responses.

## Registration Gate & Brute-Force Protection

- `GET /api/auth/config` exposes `{"allow_registration": bool}` so the frontend conditionally hides registration.
- `POST /api/auth/register` returns `403 Forbidden` with zero DB side effects when `ALLOW_REGISTRATION=false`.
- `POST /api/auth/login` enforces an in-memory sliding-window rate limiter per originating client IP (`429 Too Many Requests`), resolving client IP in priority order: `CF-Connecting-IP` -> first IP in `X-Forwarded-For` -> direct socket peer IP.

## Tenant Isolation, Data Export & Deletion

- All authenticated endpoints depend on `get_current_user` and filter every query by `user_id == current_user.id`.
- `PUT /api/users/password` requires verifying the current password before updating and rotates the session cookie.
- `GET /api/users/export?format=json|csv` exports only the authenticated user's records across all financial tables (including saved payoff plans); SMTP passwords (`smtp_password_encrypted`) are never exported or returned by any endpoint (`has_smtp_password: bool` is exposed instead).
- `POST /api/users/me/restore` validates uploaded JSON backups (supporting `dry_run=true` preview and requiring `confirm=true` to execute) and performs an atomic, tenant-scoped replace strictly for `current_user.id`. All primary keys are regenerated and internal foreign keys remapped so backups exported from any account cannot collide with or modify another user's rows. User login credentials (`password_hash`, `username`, `email`) are never overwritten, and existing encrypted SMTP credentials are never copied to a different `smtp_host` or `smtp_username`.
- Per-account SMTP relay passwords are encrypted at rest with authenticated Fernet encryption (`cryptography.fernet.Fernet`) using a key derived from `SECRET_KEY`, and SMTP error logs sanitize credentials before persistence or display.
- `DELETE /api/users/me` permanently deletes the authenticated user and cascades deletion across all owned tables (including email notification settings and delivery logs), clearing the session cookie.
