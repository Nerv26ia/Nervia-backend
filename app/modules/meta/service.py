"""Meta webhook verification and payload handling."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


def meta_app_secret(app_secret_override: str, instagram_client_secret: str) -> str:
    """App Secret for X-Hub-Signature-256; optional dedicated override."""
    s = (app_secret_override or "").strip()
    if s:
        return s
    return (instagram_client_secret or "").strip()


def verify_x_hub_signature_256(body: bytes, signature_header: str | None, app_secret: str) -> bool:
    """
    Validate Meta webhook POST signature (X-Hub-Signature-256: sha256=<hex>).
    See: https://developers.facebook.com/docs/graph-api/webhooks/getting-started#validate-payloads
    """
    if not app_secret or not signature_header:
        return False
    parts = signature_header.split("=", 1)
    if len(parts) != 2 or parts[0] != "sha256":
        return False
    expected_hex = parts[1]
    digest = hmac.new(app_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, expected_hex)


def handle_webhook_payload(payload: dict[str, Any]) -> None:
    """
    Process a verified Meta webhook JSON body.
    Extend this to route instagram / page events into domain logic (DB, queues).
    """
    obj = payload.get("object")
    entries = payload.get("entry")
    logger.info(
        "Meta webhook received: object=%s entries=%s",
        obj,
        len(entries) if isinstance(entries, list) else "n/a",
    )
    if logger.isEnabledFor(logging.DEBUG):
        try:
            logger.debug("Meta webhook payload: %s", json.dumps(payload)[:8000])
        except (TypeError, ValueError):
            logger.debug("Meta webhook payload (repr): %r", payload)
