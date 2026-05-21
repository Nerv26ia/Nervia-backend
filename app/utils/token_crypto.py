"""
Fernet symmetric encryption for OAuth tokens at rest.

If TOKEN_ENCRYPTION_KEY is not set, derives a stable key from SECRET_KEY (development
only). Production deployments MUST set TOKEN_ENCRYPTION_KEY (44-byte urlsafe base64).
"""
from __future__ import annotations

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings

logger = logging.getLogger(__name__)

_fernet: Fernet | None = None


def _build_fernet() -> Fernet:
    key = (settings.TOKEN_ENCRYPTION_KEY or "").strip()
    if not key:
        logger.warning(
            "TOKEN_ENCRYPTION_KEY not set; deriving key from SECRET_KEY (not recommended for production)"
        )
        digest = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
        key = base64.urlsafe_b64encode(digest).decode("ascii")
    return Fernet(key.encode("ascii") if isinstance(key, str) else key)


def get_fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        _fernet = _build_fernet()
    return _fernet


def encrypt_str(plain: str) -> str:
    """Return urlsafe ciphertext string (Fernet token as ascii)."""
    if not plain:
        raise ValueError("Cannot encrypt empty string")
    token = get_fernet().encrypt(plain.encode("utf-8"))
    return token.decode("ascii")


def decrypt_str(token: str) -> str:
    try:
        return get_fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as e:
        raise ValueError("Invalid ciphertext or wrong encryption key") from e
