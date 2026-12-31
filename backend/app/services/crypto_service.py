import base64
import binascii
from collections.abc import Sequence
import hashlib
import json
import secrets

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

_V2_PREFIX = "v2$"
_V2_PBKDF2_ITERATIONS = 600_000
_V2_SALT_BYTES = 16


class CredentialDecryptionError(ValueError):
    """Raised when an encrypted credential cannot be decrypted with the active encryption key(s)."""


def _derive_v1_fernet_key(secret_key: str) -> bytes:
    """Legacy v1 key derivation (single-round SHA-256), retained strictly for fallback decryption."""
    digest = hashlib.sha256(
        b"finance-tracking:smtp-secret:v1:" + secret_key.encode("utf-8")
    ).digest()
    return base64.urlsafe_b64encode(digest)


def _derive_fernet_key(secret_key: str) -> bytes:
    """Backwards-compatible alias for legacy v1 key derivation."""
    return _derive_v1_fernet_key(secret_key)


def _derive_v2_fernet_key(
    secret_key: str,
    salt: bytes,
    *,
    user_id: int | None = None,
) -> bytes:
    """Derive a per-record Fernet key via PBKDF2-HMAC-SHA256 with domain & user separation."""
    context = f"user:{user_id}".encode("ascii") if user_id is not None else b"global"
    kdf_salt = b"finance-tracking:smtp-secret:v2:" + context + b":" + salt
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        secret_key.encode("utf-8"),
        kdf_salt,
        _V2_PBKDF2_ITERATIONS,
        dklen=32,
    )
    return base64.urlsafe_b64encode(derived)


def _collect_candidate_keys(
    secret_key: str,
    fallback_keys: Sequence[str] | None = None,
) -> list[str]:
    keys: list[str] = []
    if secret_key:
        keys.append(secret_key)
    if fallback_keys:
        for candidate in fallback_keys:
            if candidate and candidate not in keys:
                keys.append(candidate)
    return keys


def encrypt_secret(
    plaintext: str,
    secret_key: str,
    *,
    user_id: int | None = None,
) -> str:
    """Encrypt a secret string using PBKDF2-HMAC-SHA256 key derivation and Fernet authentication."""
    salt = secrets.token_bytes(_V2_SALT_BYTES)
    fernet = Fernet(_derive_v2_fernet_key(secret_key, salt, user_id=user_id))
    envelope = json.dumps(
        {"v": 2, "u": user_id, "s": plaintext},
        separators=(",", ":"),
    ).encode("utf-8")
    token = fernet.encrypt(envelope).decode("ascii")
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    return f"{_V2_PREFIX}{salt_b64}${token}"


def decrypt_secret(
    ciphertext: str,
    secret_key: str,
    *,
    fallback_keys: Sequence[str] | None = None,
    user_id: int | None = None,
) -> str:
    """Decrypt a v2 (PBKDF2 + user-bound) or legacy v1 encrypted secret string."""
    candidate_keys = _collect_candidate_keys(secret_key, fallback_keys)
    if not candidate_keys:
        raise CredentialDecryptionError(
            "Unable to decrypt saved SMTP password. Please re-enter and save your SMTP password."
        )

    try:
        if ciphertext.startswith(_V2_PREFIX):
            parts = ciphertext.split("$")
            if len(parts) != 3 or parts[0] != "v2":
                raise ValueError("Malformed v2 ciphertext format")
            salt = base64.urlsafe_b64decode(parts[1].encode("ascii"))
            if len(salt) != _V2_SALT_BYTES:
                raise ValueError("Invalid v2 salt length")
            multi = MultiFernet(
                [
                    Fernet(_derive_v2_fernet_key(key, salt, user_id=user_id))
                    for key in candidate_keys
                ]
            )
            raw_payload = multi.decrypt(parts[2].encode("ascii")).decode("utf-8")
            envelope = json.loads(raw_payload)
            if (
                not isinstance(envelope, dict)
                or envelope.get("v") != 2
                or envelope.get("u") != user_id
                or not isinstance(envelope.get("s"), str)
            ):
                raise ValueError("Decrypted payload context mismatch")
            return envelope["s"]

        # Legacy v1 fallback: single-round unsalted SHA-256 Fernet token.
        multi_v1 = MultiFernet(
            [Fernet(_derive_v1_fernet_key(key)) for key in candidate_keys]
        )
        return multi_v1.decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, TypeError, UnicodeDecodeError, binascii.Error) as exc:
        raise CredentialDecryptionError(
            "Unable to decrypt saved SMTP password. Please re-enter and save your SMTP password."
        ) from exc
