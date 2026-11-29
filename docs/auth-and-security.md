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
- `GET /api/users/export?format=json|csv` exports only the authenticated user's records across all financial tables.
- `DELETE /api/users/me` permanently deletes the authenticated user and cascades deletion across all owned tables, clearing the session cookie.
