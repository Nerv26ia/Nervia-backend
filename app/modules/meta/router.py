"""Meta (Instagram / Facebook) Webhooks — subscription verify (GET) and events (POST)."""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from app.config import settings
from app.modules.meta.service import (
    handle_webhook_payload,
    meta_app_secret,
    verify_x_hub_signature_256,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/meta", tags=["meta"])


def _normalize_verify_token(value: str | None) -> str:
    """Strip whitespace and BOM from pasted .env / Meta dashboard values."""
    if value is None:
        return ""
    return value.strip().strip("\ufeff")


def _get_hub_mode(qp) -> str | None:
    m = qp.get("hub.mode")
    if m is None or m == "":
        m = qp.get("hub_mode")
    return m


def _get_hub_challenge(qp) -> str | None:
    c = qp.get("hub.challenge")
    if c is None or c == "":
        c = qp.get("hub_challenge")
    return c


def _get_incoming_verify_token(qp) -> str:
    """Meta uses hub.verify_token; some stacks also mirror hub_verify_token."""
    v = qp.get("hub.verify_token")
    if v is None or v == "":
        v = qp.get("hub_verify_token")
    return _normalize_verify_token(v)


def _meta_webhook_verify_impl(request: Request) -> Response:
    """
    Meta sends GET with hub.mode=subscribe, hub.verify_token, hub.challenge.
    Read query params from the request (avoids edge cases with dotted names in some proxies).
    Respond with hub.challenge as plain text when the token matches.
    """
    qp = request.query_params
    hub_mode = _get_hub_mode(qp)
    hub_challenge = _get_hub_challenge(qp)
    hub_verify_token = _get_incoming_verify_token(qp)

    expected = _normalize_verify_token(settings.META_WEBHOOK_VERIFY_TOKEN)

    print(f"expected: {expected}")
    print(f"hub_verify_token: {hub_verify_token}")
    print(f"hub_mode: {hub_mode}")
    print(f"hub_challenge: {hub_challenge}")
    print(f"qp: {qp}")


    if not expected:
        logger.error("Meta webhook verify: META_WEBHOOK_VERIFY_TOKEN is empty on server")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": "META_WEBHOOK_VERIFY_TOKEN is not configured",
                "fix": (
                    "On the server that runs this API, set META_WEBHOOK_VERIFY_TOKEN in backend/.env "
                    "to the exact same string as Meta → Webhooks → Verify token, then restart "
                    "(e.g. docker compose restart api, or systemd/pm2 reload)."
                ),
            },
        )

    # Browser / curl without query params: not a Meta verify call — avoid confusing "Invalid hub.mode".
    has_any_hub_param = (
        hub_mode is not None
        or hub_challenge is not None
        or qp.get("hub.verify_token") is not None
        or qp.get("hub_verify_token") is not None
    )
    if not has_any_hub_param:
        return JSONResponse(
            status_code=200,
            content={
                "ok": True,
                "message": (
                    "Meta webhook URL is active. Meta verification sends GET with query parameters "
                    "hub.mode=subscribe, hub.verify_token, and hub.challenge. "
                    "Opening this URL in a browser without those parameters is expected to show this message."
                ),
                "meta_webhook_verify_token_configured": True,
                "callback_url_for_meta": "Use the same host as in Meta (e.g. https://app.yourdomain.com/api/meta/webhooks). "
                "If Meta verification fails, ensure your reverse proxy forwards the full query string to this service.",
            },
        )

    mode_ok = (hub_mode or "").strip().lower() == "subscribe"
    if not mode_ok:
        logger.warning(
            "Meta webhook verify: bad hub.mode=%r",
            hub_mode,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Invalid hub.mode (expected subscribe). "
                "If Meta verification fails, your load balancer may be stripping query parameters — "
                "check nginx/Caddy proxy_pass preserves ?hub.mode=..."
            ),
        )

    if hub_challenge is None or hub_challenge == "":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing hub.challenge")

    if hub_verify_token != expected:
        logger.warning(
            "Meta webhook verify: token mismatch (META_WEBHOOK_VERIFY_TOKEN vs Meta request). "
            "len expected=%s len from Meta=%s. "
            "Re-copy the Verify token from Meta → Webhooks (no extra spaces). "
            "If lengths match but it still fails, check lookalikes: I (eye) vs l (ell) vs 1.",
            len(expected),
            len(hub_verify_token),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Verification token mismatch. "
                "Set META_WEBHOOK_VERIFY_TOKEN in backend/.env to exactly match Meta → Webhooks → Verify token "
                "(watch for I vs l vs 1 in the middle of the string)."
            ),
        )

    logger.info("Meta webhook verify: OK (challenge accepted)")
    return PlainTextResponse(
        content=str(hub_challenge),
        status_code=200,
        media_type="text/plain; charset=utf-8",
    )


@router.get("/webhooks", summary="Meta webhook verify (Meta GET challenge)")
def meta_webhook_verify(request: Request):
    """Public GET used by Meta when you click Verify in the developer console."""
    return _meta_webhook_verify_impl(request)


@router.get("/webhooks/", include_in_schema=False)
def meta_webhook_verify_trailing_slash(request: Request):
    """Same handler; some clients request a trailing slash. Hidden from Swagger to avoid duplicates."""
    return _meta_webhook_verify_impl(request)


@router.post("/webhooks")
async def meta_webhook_events(request: Request):
    """Receive signed JSON webhook payloads from Meta."""
    body = await request.body()
    secret = meta_app_secret(settings.META_WEBHOOK_APP_SECRET, settings.INSTAGRAM_CLIENT_SECRET)
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Set META_WEBHOOK_APP_SECRET or INSTAGRAM_CLIENT_SECRET (Meta App Secret) to verify webhooks",
        )

    sig = request.headers.get("X-Hub-Signature-256")
    if not verify_x_hub_signature_256(body, sig, secret):
        logger.warning("Meta webhook: invalid or missing X-Hub-Signature-256")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid signature")

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON body")

    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="JSON must be an object")

    handle_webhook_payload(payload)
    return {"status": "ok"}
