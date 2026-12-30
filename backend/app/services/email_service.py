import asyncio
import base64
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr
import html
import ipaddress
import smtplib
import socket
import ssl


class EmailDeliveryError(RuntimeError):
    """Sanitized SMTP delivery failure that never exposes credentials."""


DEFAULT_SMTP_ALLOWED_PORTS: frozenset[int] = frozenset({25, 465, 587, 2525})


@dataclass(frozen=True, slots=True)
class SmtpRelayConfig:
    host: str
    port: int
    security: str  # 'starttls' | 'ssl' | 'none'
    username: str = ""
    password: str | None = None
    from_email: str = ""
    from_name: str = "Debt & Cashflow Tracker"
    timeout_seconds: int = 15
    allow_private_hosts: bool = False
    allowed_ports: frozenset[int] = DEFAULT_SMTP_ALLOWED_PORTS


def validate_smtp_target(
    host: str,
    port: int,
    *,
    allow_private_hosts: bool = False,
    allowed_ports: frozenset[int] = DEFAULT_SMTP_ALLOWED_PORTS,
) -> None:
    """Block SSRF/internal port probing via user-configured SMTP host and port."""
    cleaned_host = host.strip()
    if not cleaned_host or any(c.isspace() or ord(c) < 32 for c in cleaned_host):
        raise EmailDeliveryError("SMTP host is invalid.")
    if allowed_ports and int(port) not in allowed_ports:
        allowed_str = ", ".join(str(p) for p in sorted(allowed_ports))
        raise EmailDeliveryError(
            f"SMTP port {port} is not allowed. Permitted ports: {allowed_str}."
        )
    if allow_private_hosts:
        return

    try:
        addr_infos = socket.getaddrinfo(cleaned_host, int(port), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise EmailDeliveryError("Unable to resolve SMTP host.") from exc

    if not addr_infos:
        raise EmailDeliveryError("Unable to resolve SMTP host.")

    for info in addr_infos:
        raw_ip = info[4][0]
        try:
            ip = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise EmailDeliveryError("SMTP host resolved to an invalid address.") from exc
        if not ip.is_global:
            raise EmailDeliveryError(
                "SMTP host resolves to a private, loopback, or non-routable IP address."
            )


def _strip_header_newlines(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").strip()


def sanitize_smtp_error(exc: Exception, *, password: str | None = None, username: str = "") -> str:
    """Build a concise, safe error message guaranteed not to leak SMTP passwords."""
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        raw = "SMTP authentication failed. Check your username and password."
    elif isinstance(exc, smtplib.SMTPConnectError):
        raw = f"Unable to connect to SMTP server (code {exc.smtp_code})."
    elif isinstance(exc, smtplib.SMTPRecipientsRefused):
        raw = "SMTP server rejected the recipient address."
    elif isinstance(exc, smtplib.SMTPSenderRefused):
        raw = "SMTP server rejected the sender (From) address."
    elif isinstance(exc, (TimeoutError, socket.timeout)):
        raw = "SMTP connection timed out."
    elif isinstance(exc, ssl.SSLError):
        raw = f"TLS/SSL negotiation failed: {exc.reason or exc}"
    elif isinstance(exc, smtplib.SMTPException):
        raw = f"SMTP error: {exc}"
    else:
        raw = f"SMTP connection error: {exc}"

    sanitized = raw
    if password:
        sanitized = sanitized.replace(password, "[REDACTED]")
        b64_pw = base64.b64encode(password.encode("utf-8")).decode("ascii")
        sanitized = sanitized.replace(b64_pw, "[REDACTED]")
        if username:
            auth_plain = base64.b64encode(
                f"\x00{username}\x00{password}".encode("utf-8")
            ).decode("ascii")
            sanitized = sanitized.replace(auth_plain, "[REDACTED]")

    sanitized = sanitized.replace("\r", " ").replace("\n", " ").strip()
    return sanitized[:500]


def build_email_message(
    *,
    from_email: str,
    from_name: str,
    to_email: str,
    subject: str,
    text_body: str,
    html_body: str,
) -> EmailMessage:
    """Create a multipart text/plain + text/html EmailMessage with sanitized headers."""
    msg = EmailMessage()
    clean_from_email = _strip_header_newlines(from_email)
    clean_from_name = _strip_header_newlines(from_name)
    clean_to_email = _strip_header_newlines(to_email)
    clean_subject = _strip_header_newlines(subject)

    msg["From"] = (
        formataddr((clean_from_name, clean_from_email)) if clean_from_name else clean_from_email
    )
    msg["To"] = clean_to_email
    msg["Subject"] = clean_subject
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")
    return msg


def send_email_sync(
    relay: SmtpRelayConfig,
    *,
    to_email: str,
    subject: str,
    text_body: str,
    html_body: str,
) -> None:
    """Synchronously send a multipart email via SMTP with strict socket timeout."""
    if not relay.host.strip():
        raise EmailDeliveryError("SMTP host is not configured.")
    validate_smtp_target(
        relay.host,
        relay.port,
        allow_private_hosts=relay.allow_private_hosts,
        allowed_ports=relay.allowed_ports,
    )
    if not relay.from_email.strip():
        raise EmailDeliveryError("Sender (From) email address is not configured.")
    if not to_email.strip():
        raise EmailDeliveryError("Recipient email address is not configured.")

    message = build_email_message(
        from_email=relay.from_email,
        from_name=relay.from_name,
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
    )

    security = relay.security.lower()
    timeout = max(1, int(relay.timeout_seconds))
    tls_context = ssl.create_default_context()

    try:
        if security == "ssl":
            with smtplib.SMTP_SSL(
                relay.host,
                relay.port,
                timeout=timeout,
                context=tls_context,
            ) as server:
                server.ehlo()
                if relay.username:
                    server.login(relay.username, relay.password or "")
                server.send_message(message)
        elif security == "starttls":
            with smtplib.SMTP(relay.host, relay.port, timeout=timeout) as server:
                server.ehlo()
                server.starttls(context=tls_context)
                server.ehlo()
                if relay.username:
                    server.login(relay.username, relay.password or "")
                server.send_message(message)
        elif security == "none":
            if relay.username or relay.password:
                raise EmailDeliveryError(
                    "Refusing to send SMTP credentials over an unencrypted connection. Use STARTTLS or SSL/TLS."
                )
            with smtplib.SMTP(relay.host, relay.port, timeout=timeout) as server:
                server.ehlo()
                server.send_message(message)
        else:
            raise EmailDeliveryError(f"Unsupported SMTP security mode: {relay.security}")
    except EmailDeliveryError:
        raise
    except Exception as exc:
        raise EmailDeliveryError(
            sanitize_smtp_error(exc, password=relay.password, username=relay.username)
        ) from exc


async def send_email(
    relay: SmtpRelayConfig,
    *,
    to_email: str,
    subject: str,
    text_body: str,
    html_body: str,
) -> None:
    """Asynchronously send a multipart email without blocking the event loop."""
    await asyncio.to_thread(
        send_email_sync,
        relay,
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
    )


def render_test_email(username: str, relay_host: str, relay_port: int, security: str) -> tuple[str, str, str]:
    """Render subject, plain text, and HTML bodies for a test SMTP message."""
    subject = "Debt & Cashflow Tracker — SMTP Test Email"
    text_body = (
        f"Hello {username},\n\n"
        "This is a test email from your Debt & Cashflow Tracker instance.\n"
        f"Your SMTP relay ({relay_host}:{relay_port}, security: {security.upper()}) "
        "is configured and able to deliver notifications.\n\n"
        "You will receive alerts for upcoming items, projected low balances, and missed/overdue items "
        "according to your notification preferences.\n"
    )
    safe_user = html.escape(username)
    safe_host = html.escape(relay_host)
    safe_sec = html.escape(security.upper())
    html_body = f"""<!doctype html>
<html>
  <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #0f172a; background: #f8fafc; padding: 24px;">
    <div style="max-width: 560px; margin: 0 auto; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 24px;">
      <h2 style="margin: 0 0 12px; color: #059669;">SMTP Relay Connected</h2>
      <p style="margin: 0 0 12px; font-size: 14px; line-height: 1.5;">
        Hello <strong>{safe_user}</strong>,
      </p>
      <p style="margin: 0 0 16px; font-size: 14px; line-height: 1.5;">
        This is a test email from your <strong>Debt &amp; Cashflow Tracker</strong> instance.
        Your SMTP relay is working properly and ready to send financial alerts.
      </p>
      <div style="background: #f1f5f9; border-radius: 8px; padding: 12px 16px; font-size: 13px; color: #334155;">
        <div><strong>SMTP Host:</strong> {safe_host}:{relay_port}</div>
        <div><strong>Security:</strong> {safe_sec}</div>
      </div>
    </div>
  </body>
</html>"""
    return subject, text_body, html_body


def render_invite_email(
    *,
    inviter_username: str,
    role_label: str,
    invite_url: str,
    expires_at_display: str,
) -> tuple[str, str, str]:
    """Render subject, plain text, and HTML bodies for a workspace invitation email."""
    subject = f"You're invited to {inviter_username}'s Debt & Cashflow Tracker"
    text_body = (
        f"Hello,\n\n"
        f"{inviter_username} has invited you to join their Debt & Cashflow Tracker workspace "
        f"with {role_label} access.\n\n"
        f"Accept your invitation here:\n{invite_url}\n\n"
        f"This invitation expires on {expires_at_display}.\n"
    )
    safe_inviter = html.escape(inviter_username)
    safe_role = html.escape(role_label)
    safe_url = html.escape(invite_url, quote=True)
    safe_expires = html.escape(expires_at_display)
    html_body = f"""<!doctype html>
<html>
  <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #0f172a; background: #f8fafc; padding: 24px;">
    <div style="max-width: 560px; margin: 0 auto; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 24px;">
      <h2 style="margin: 0 0 12px; color: #059669;">Workspace Invitation</h2>
      <p style="margin: 0 0 12px; font-size: 14px; line-height: 1.5;">
        <strong>{safe_inviter}</strong> has invited you to join their
        <strong>Debt &amp; Cashflow Tracker</strong> workspace with
        <strong>{safe_role}</strong> access.
      </p>
      <p style="margin: 18px 0;">
        <a href="{safe_url}" style="display: inline-block; background: #059669; color: #ffffff; text-decoration: none; font-weight: 600; font-size: 14px; padding: 10px 18px; border-radius: 8px;">Accept Invitation</a>
      </p>
      <p style="margin: 0 0 8px; font-size: 12px; color: #64748b; word-break: break-all;">
        Or copy this link: {safe_url}
      </p>
      <p style="margin: 12px 0 0; font-size: 12px; color: #64748b;">
        This invitation expires on {safe_expires}.
      </p>
    </div>
  </body>
</html>"""
    return subject, text_body, html_body
