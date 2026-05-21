"""OAuth routes — Instagram Business Login (Facebook dialog + Graph API)."""

from __future__ import annotations

import logging
import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_tenant
from app.modules.oauth import linkedin_oauth as li_oauth
from app.modules.oauth import instagram_oauth as ig_oauth
from app.modules.oauth import meta_compliance
from app.modules.social.models import PlatformType
from app.modules.social.schemas import SocialAccountCreate
from app.modules.social.service import SocialService
from app.modules.tenants.models import Tenant

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/oauth", tags=["oauth"])


class InstagramAuthorizationUrlRequest(BaseModel):
    """Nervia client UUID (the customer / brand) to attach the IG account to."""

    client_id: str = Field(..., min_length=1, description="clients.id UUID")


class InstagramAuthorizationUrlResponse(BaseModel):
    authorization_url: str


class LinkedInAuthorizationUrlRequest(BaseModel):
    client_id: str = Field(..., min_length=1, description="clients.id UUID")


class LinkedInAuthorizationUrlResponse(BaseModel):
    authorization_url: str


def _frontend_base() -> str:
    base = (settings.FRONTEND_PUBLIC_URL or "").strip().rstrip("/")
    if base:
        return base
    # Dev fallback so callback never hard-fails if only API URL is set
    return "http://localhost:5173"


def _meta_app_secret() -> str:
    s = (settings.INSTAGRAM_CLIENT_SECRET or "").strip()
    if not s:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="INSTAGRAM_CLIENT_SECRET is not set (required to verify Meta signed_request).",
        )
    return s


@router.api_route("/meta/deauthorize", methods=["GET", "POST"])
async def meta_deauthorize_callback(request: Request):
    """
    Meta POSTs `signed_request` when a user removes your app.
    Paste URL into Meta → Business Login: "URL de devolución de llamada para autorización cancelada".
    GET returns a short JSON for browser checks (Meta still uses POST in production).
    """
    if request.method == "GET":
        return JSONResponse(
            {
                "service": "nervia-api",
                "message": (
                    "Meta sends POST (form field signed_request) when a user removes your app. "
                    "A browser GET only verifies this URL is reachable."
                ),
            }
        )

    form = await request.form()
    sr = form.get("signed_request")
    if not sr or not isinstance(sr, str):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="missing signed_request")
    try:
        data = meta_compliance.parse_signed_request(sr, _meta_app_secret())
    except ValueError as e:
        logger.warning("deauthorize: invalid signed_request: %s", e)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid signed_request") from e
    uid = data.get("user_id")
    logger.info("Meta deauthorize: user_id=%s", uid)
    # Extend: revoke stored Meta-linked tokens for this user when you map user_id → tenant.
    return JSONResponse(content={"success": True})


@router.api_route("/meta/data-deletion", methods=["GET", "POST"])
async def meta_data_deletion_callback(request: Request):
    """
    Meta "URL de solicitud de eliminación de datos".
    POST: form field `signed_request` — respond with JSON { "url", "confirmation_code" }.
    GET: short info JSON (browsers / verification).
    """
    if request.method == "GET":
        return JSONResponse(
            {
                "service": "nervia-api",
                "message": (
                    "Meta sends POST with signed_request. Response includes confirmation_code and status URL."
                ),
            }
        )

    form = await request.form()
    sr = form.get("signed_request")
    if not sr or not isinstance(sr, str):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="missing signed_request")
    try:
        data = meta_compliance.parse_signed_request(sr, _meta_app_secret())
    except ValueError as e:
        logger.warning("data-deletion: invalid signed_request: %s", e)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid signed_request") from e
    uid = data.get("user_id")
    code = secrets.token_urlsafe(16)
    front = _frontend_base()
    status_url = f"{front}/?data_deletion_confirmation={code}"
    logger.info("Meta data deletion request: user_id=%s confirmation_code=%s", uid, code)
    # Extend: enqueue job to delete data for this Meta user_id.
    return JSONResponse(
        {
            "url": status_url,
            "confirmation_code": code,
        }
    )


@router.get("/meta/compliance-urls")
def meta_compliance_urls():
    """Suggested URLs — same scheme/host as your Instagram OAuth redirect (Nervia: app.nervia.io)."""
    try:
        cb = ig_oauth.get_callback_redirect_uri()
    except ValueError:
        cb = ""
    if cb and cb.startswith("https://"):
        from urllib.parse import urlparse

        u = urlparse(cb)
        base = f"{u.scheme}://{u.netloc}".rstrip("/")
    else:
        base = (settings.APP_PUBLIC_API_URL or "").strip().rstrip("/") or "https://app.nervia.io"
    return {
        "oauth_redirect": f"{base}/api/oauth/instagram/callback",
        "deauthorize_callback": f"{base}/api/oauth/meta/deauthorize",
        "data_deletion": f"{base}/api/oauth/meta/data-deletion",
        "note": "Use the HTTPS origin that serves FastAPI under /api (Nervia production: https://app.nervia.io).",
    }


@router.post(
    "/linkedin/authorization-url",
    response_model=LinkedInAuthorizationUrlResponse,
)
def linkedin_authorization_url(
    body: LinkedInAuthorizationUrlRequest,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(get_current_tenant),
):
    SocialService.assert_client_in_tenant(db, body.client_id, str(tenant.id))
    try:
        li_oauth.get_callback_redirect_uri()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    state = li_oauth.create_oauth_state(body.client_id, str(tenant.id))
    try:
        url = li_oauth.build_authorize_url(state)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return LinkedInAuthorizationUrlResponse(authorization_url=url)


@router.get("/linkedin/callback")
def linkedin_oauth_callback(
    request: Request,
    db: Session = Depends(get_db),
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
    error_description: str | None = Query(None),
):
    front = _frontend_base()

    def redirect_status(
        ok: bool,
        msg: str = "",
        *,
        social_client_id: str | None = None,
    ) -> RedirectResponse:
        params: list[tuple[str, str]] = [("linkedin_oauth", "success" if ok else "error")]
        if not ok and msg:
            params.append(("reason", msg[:500]))
        if social_client_id:
            params.append(("social_client_id", str(social_client_id)))
        q = urlencode(params)
        return RedirectResponse(url=f"{front}/?{q}", status_code=302)

    if error:
        logger.info("LinkedIn OAuth denied: %s %s", error, error_description)
        return redirect_status(False, error_description or error)
    if not code or not state:
        q = (request.url.query or "")[:300]
        logger.info(
            "LinkedIn OAuth callback: missing code/state (query_len=%s query=%r)",
            len(request.url.query or ""),
            q,
        )
        return redirect_status(False, "missing_code_or_state")

    decoded = li_oauth.safe_decode_state(state)
    if not decoded:
        return redirect_status(False, "invalid_state")

    nervia_client_id = decoded.get("cid")
    tenant_id = decoded.get("tid")
    if not nervia_client_id or not tenant_id:
        return redirect_status(False, "invalid_state_payload")

    cid = str(nervia_client_id)

    try:
        token_payload = li_oauth.exchange_code_for_token(code)
        access_token = str(token_payload["access_token"])
        expires_in = int(token_payload.get("expires_in") or 0)
        person_id, display_name = li_oauth.fetch_profile(access_token)
        token_expires_at = None
        if expires_in > 0:
            from datetime import datetime, timedelta, timezone

            token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
        scope_text = str(token_payload.get("scope") or "").strip()
        scopes = [s for s in scope_text.split(" ") if s] or None
        SocialService.create_account(
            db,
            SocialAccountCreate(
                client_id=cid,
                platform=PlatformType.LINKEDIN,
                account_name=display_name or "LinkedIn",
                access_token=access_token,
                refresh_token=None,
                token_expires_at=token_expires_at,
                scopes=scopes,
                account_id=person_id,
                metadata={"source": "linkedin_oauth"},
            ),
            tenant_id=str(tenant_id),
        )
    except HTTPException as exc:
        logger.warning("Could not persist LinkedIn account: %s", exc.detail)
        return redirect_status(False, str(exc.detail), social_client_id=cid)
    except Exception as exc:
        logger.exception("LinkedIn OAuth callback failed")
        return redirect_status(False, str(exc), social_client_id=cid)

    return redirect_status(True, social_client_id=cid)


@router.get("/linkedin/callback/debug")
def linkedin_callback_debug():
    """Shows the LinkedIn callback URL to paste into LinkedIn app settings."""
    try:
        uri = li_oauth.get_callback_redirect_uri()
    except ValueError as exc:
        return JSONResponse(
            status_code=503,
            content={"configured": False, "error": str(exc)},
        )
    return {
        "callback_url": uri,
        "hint": "Paste this exact URL into LinkedIn OAuth redirect URLs.",
    }


@router.post(
    "/instagram/authorization-url",
    response_model=InstagramAuthorizationUrlResponse,
)
def instagram_authorization_url(
    body: InstagramAuthorizationUrlRequest,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(get_current_tenant),
):
    """
    Returns an OAuth URL to open in the browser (window.location = url).
    Default matches Meta “URL de inserción” (instagram.com/oauth/authorize).
    Set INSTAGRAM_OAUTH_DIALOG=facebook for the Facebook Login dialog instead.
    After approval, Meta redirects to GET /api/oauth/instagram/callback.
    """
    SocialService.assert_client_in_tenant(db, body.client_id, str(tenant.id))
    try:
        ig_oauth.get_callback_redirect_uri()
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)) from e

    state = ig_oauth.create_oauth_state(body.client_id, str(tenant.id))
    try:
        url = ig_oauth.build_authorize_url_for_config(state)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)) from e

    return InstagramAuthorizationUrlResponse(authorization_url=url)


@router.get("/instagram/callback")
def instagram_oauth_callback(
    request: Request,
    db: Session = Depends(get_db),
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
    error_description: str | None = Query(None),
):
    """
    Meta redirects here after Instagram Business Login.
    Register the exact URL in Meta: https://<api-host>/api/oauth/instagram/callback
    """
    front = _frontend_base()

    def redirect_status(
        ok: bool,
        msg: str = "",
        *,
        social_client_id: str | None = None,
    ) -> RedirectResponse:
        params: list[tuple[str, str]] = [("instagram_oauth", "success" if ok else "error")]
        if not ok and msg:
            params.append(("reason", msg[:500]))
        if social_client_id:
            params.append(("social_client_id", str(social_client_id)))
        q = urlencode(params)
        return RedirectResponse(url=f"{front}/?{q}", status_code=302)

    if error:
        logger.info("Instagram OAuth denied: %s %s", error, error_description)
        return redirect_status(False, error_description or error)

    if not code or not state:
        # 302 to frontend with instagram_oauth=error — normal if someone opens this URL without Meta's query string.
        # If Meta's redirect truly had code/state but they are missing here, the reverse proxy stripped the query.
        q = (request.url.query or "")[:300]
        logger.info(
            "Instagram OAuth callback: missing code/state (redirecting with error). query_len=%s query=%r",
            len(request.url.query or ""),
            q,
        )
        return redirect_status(False, "missing_code_or_state")

    decoded = ig_oauth.safe_decode_state(state)
    if not decoded:
        return redirect_status(False, "invalid_state")

    nervia_client_id = decoded.get("cid")
    tenant_id = decoded.get("tid")
    if not nervia_client_id or not tenant_id:
        return redirect_status(False, "invalid_state_payload")

    cid = str(nervia_client_id)

    def _persist(access_token: str, ig_id: str, username: str, meta: dict) -> None:
        SocialService.create_account(
            db,
            SocialAccountCreate(
                client_id=cid,
                platform=PlatformType.INSTAGRAM,
                account_name=username or "Instagram",
                access_token=access_token,
                account_id=ig_id,
                metadata=meta,
            ),
            tenant_id=str(tenant_id),
        )

    # 1) Meta “URL de inserción” uses instagram.com/oauth/authorize → exchange at api.instagram.com
    try:
        long_t, ig_id, username = ig_oauth.complete_instagram_native_oauth(code)
        try:
            _persist(long_t, ig_id, username, {"source": "instagram_native_oauth"})
            return redirect_status(True, social_client_id=cid)
        except HTTPException as e:
            logger.warning("Could not persist Instagram account (native): %s", e.detail)
            return redirect_status(False, str(e.detail), social_client_id=cid)
        except Exception as e:
            logger.exception("Instagram native persist failed")
            return redirect_status(False, str(e), social_client_id=cid)
    except ValueError as e_ig:
        logger.info("Instagram native OAuth failed (will try Facebook OAuth if this was a Facebook code): %s", e_ig)

    # 2) Facebook Login dialog → Graph token exchange + Page linked IG account
    try:
        short_token = ig_oauth.exchange_code_for_short_lived_token(code)
        user_token = ig_oauth.exchange_for_long_lived_user_token(short_token)
        page_token, ig_id, username = ig_oauth.fetch_instagram_connection(user_token)
    except ValueError as e:
        logger.warning("Facebook OAuth token/page step failed: %s", e)
        return redirect_status(False, str(e), social_client_id=cid)

    try:
        _persist(page_token, ig_id, username, {"source": "instagram_business_oauth_facebook"})
    except HTTPException as e:
        logger.warning("Could not persist Instagram account: %s", e.detail)
        return redirect_status(False, str(e.detail), social_client_id=cid)
    except Exception as e:
        logger.exception("Instagram OAuth persist failed")
        return redirect_status(False, str(e), social_client_id=cid)

    return redirect_status(True, social_client_id=cid)


@router.get("/instagram/callback/debug")
def instagram_callback_debug():
    """Shows the callback URL to paste into Meta (no secrets)."""
    try:
        uri = ig_oauth.get_callback_redirect_uri()
    except ValueError as e:
        return JSONResponse(
            status_code=503,
            content={"configured": False, "error": str(e)},
        )
    return {
        "callback_url": uri,
        "hint": "Paste this exact URL into Meta → Instagram → Business Login → Redirect URL.",
    }
