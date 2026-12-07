import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


class CredentialDecryptionError(ValueError):
    """Raised when an encrypted credential cannot be decrypted with the active SECRET_KEY."""


def _derive_fernet_key(secret_key: str) -> bytes:
    """Derive a deterministic 32-byte URL-safe base64 Fernet key from SECRET_KEY."""
    digest = hashlib.sha256(
        b"finance-tracking:smtp-secret:v1:" + secret_key.encode("utf-8")
    ).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_secret(plaintext: str, secret_key: str) -> str:
    """Encrypt a secret string using authenticated Fernet encryption."""
    fernet = Fernet(_derive_fernet_key(secret_key))
    return fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str, secret_key: str) -> str:
    """Decrypt a Fernet-encrypted secret string."""
    fernet = Fernet(_derive_fernet_key(secret_key))
    try:
        return fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeDecodeError) as exc:
        raise CredentialDecryptionError(
            "Unable to decrypt saved SMTP password. Please re-enter and save your SMTP password."
        ) from exc
