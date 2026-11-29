# Auth & Security

## Password Storage

- Passwords are hashed with **Argon2id** (`argon2-cffi`). Plaintext passwords are never stored or returned in API responses.
- Minimum password length is 8 characters (whitespace-only passwords rejected).

## Session Cookies & Reverse Proxy Support

- Sessions use signed **HS256 JWTs** (`PyJWT`) stored in an HTTP-only cookie (`COOKIE_NAME`, default `finance_session`).
- Cookie attributes: `HttpOnly=True`, `SameSite=Lax`, `Path=/`, and `Secure=True` whenever the request arrives over HTTPS or includes `X-Forwarded-Proto: https` (supports comma-separated proxy chains).
- Uvicorn starts with `--proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-*}"`.

## Registration Gate & Brute-Force Protection

- `GET /api/auth/config` exposes `{"allow_registration": bool}` so the frontend conditionally hides registration.
- `POST /api/auth/register` returns `403 Forbidden` with zero DB side effects when `ALLOW_REGISTRATION=false`.
- `POST /api/auth/login` enforces an in-memory sliding-window rate limiter per client IP (`429 Too Many Requests`).

## Tenant Isolation, Data Export & Deletion

- All authenticated endpoints depend on `get_current_user` and filter every query by `user_id == current_user.id`.
- `PUT /api/users/password` requires verifying the current password before updating and rotates the session cookie.
- `GET /api/users/export?format=json|csv` exports only the authenticated user's records across all financial tables.
- `DELETE /api/users/me` permanently deletes the authenticated user and cascades deletion across all owned tables, clearing the session cookie.
