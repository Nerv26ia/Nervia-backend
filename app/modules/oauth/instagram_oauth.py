"""Instagram Business Login: native Instagram OAuth and/or Facebook OAuth (Graph API).

Meta distinguishes **Development** vs **Live** app modes and **Standard vs Advanced Access**
permissions — this module cannot detect Meta dashboard state via env vars alone.

**Development:** OAuth is largely limited to Meta App Roles (Administrators, Developers,
Testers). Typical external Facebook users hit errors such as insufficient developer role.

**Live:** Lets ordinary users authorize your app instead of testers only — but publishing and
Instagram Graph scopes still require **App Review–approved Advanced Access** per permission.

Env vars ``INSTAGRAM_NATIVE_OAUTH_SCOPES`` / ``INSTAGRAM_OAUTH_SCOPES`` must match permissions
actually granted after App Review (copy/paste mismatches cause OAuth or exchange failures).

See ``instagram_external_users_guidance`` on ``/api/health`` ``configuration`` when IG OAuth creds exist.
"""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import quote_plus

import requests
from jose import JWTError, jwt

from app.config import effective_instagram_oauth_callback_url, settings

logger = logging.getLogger(__name__)

INSTAGRAM_AUTH_BASE = "https://www.instagram.com/oauth/authorize"
INSTAGRAM_TOKEN_URL = "https://api.instagram.com/oauth/access_token"
INSTAGRAM_GRAPH = "https://graph.instagram.com"

STATE_TYP = "ig_oauth"


def graph_version() -> str:
    ver = (settings.FACEBOOK_GRAPH_API_VERSION or "v21.0").strip().lstrip("/")
    return ver if ver.startswith("v") else f"v{ver}"


def get_callback_redirect_uri() -> str:
    """
    Must match exactly what you enter in Meta → Instagram → Business Login → Redirect URL
    and in the OAuth dialog redirect_uri parameter.

    When using APP_PUBLIC_API_URL, set it to the site origin only (e.g. https://app.nervia.io);
    this helper appends /api/oauth/instagram/callback — do not include /api in the env value.
    """
    u = effective_instagram_oauth_callback_url()
    if u:
        return u
    raise ValueError(
        "Set INSTAGRAM_OAUTH_REDIRECT_URI or APP_PUBLIC_API_URL so the OAuth callback URL is known."
    )


def create_oauth_state(nervia_client_id: str, tenant_id: str) -> str:
    payload = {
        "typ": STATE_TYP,
        "cid": nervia_client_id,
        "tid": tenant_id,
        "exp": int(time.time()) + 15 * 60,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_oauth_state(state: str) -> dict[str, Any]:
    payload = jwt.decode(state, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    if payload.get("typ") != STATE_TYP:
        raise ValueError("Invalid state type")
    return payload


def build_instagram_native_authorize_url(state: str) -> str:
    """
    Same family of URL as Meta dashboard “URL de inserción”
    (https://www.instagram.com/oauth/authorize?...).
    """
    app_id = (settings.INSTAGRAM_CLIENT_ID or "").strip()
    if not app_id:
        raise ValueError("INSTAGRAM_CLIENT_ID is not set (Meta App ID).")
    redirect_uri = get_callback_redirect_uri()
    scopes = (settings.INSTAGRAM_NATIVE_OAUTH_SCOPES or "").strip() or (
        "instagram_business_basic,instagram_business_manage_messages,instagram_business_content_publish"
    )
    q = (
        f"client_id={quote_plus(app_id)}"
        f"&redirect_uri={quote_plus(redirect_uri)}"
        f"&scope={quote_plus(scopes)}"
        f"&response_type=code"
        f"&state={quote_plus(state)}"
    )
    return f"{INSTAGRAM_AUTH_BASE}?{q}"


def build_facebook_authorize_url(state: str) -> str:
    app_id = (settings.INSTAGRAM_CLIENT_ID or "").strip()
    if not app_id:
        raise ValueError("INSTAGRAM_CLIENT_ID is not set (Meta App ID).")
    redirect_uri = get_callback_redirect_uri()
    scopes = (settings.INSTAGRAM_OAUTH_SCOPES or "").strip() or (
        "instagram_basic,pages_show_list,instagram_content_publish,business_management"
    )
    base = f"https://www.facebook.com/{graph_version()}/dialog/oauth"
    q = (
        f"client_id={quote_plus(app_id)}"
        f"&redirect_uri={quote_plus(redirect_uri)}"
        f"&state={quote_plus(state)}"
        f"&scope={quote_plus(scopes)}"
        f"&response_type=code"
    )
    return f"{base}?{q}"


def build_authorize_url_for_config(state: str) -> str:
    """instagram (default) = Meta embed URL; facebook = Facebook Login dialog."""
    mode = (settings.INSTAGRAM_OAUTH_DIALOG or "instagram").strip().lower()
    if mode == "facebook":
        return build_facebook_authorize_url(state)
    return build_instagram_native_authorize_url(state)


def exchange_instagram_native_code(code: str) -> tuple[str, str]:
    """
    Exchange authorization code from instagram.com/oauth/authorize.
    Returns (short_lived_user_token, instagram_user_id).
    """
    redirect_uri = get_callback_redirect_uri()
    app_id = (settings.INSTAGRAM_CLIENT_ID or "").strip()
    secret = (settings.INSTAGRAM_CLIENT_SECRET or "").strip()
    if not secret:
        raise ValueError("INSTAGRAM_CLIENT_SECRET is not set.")
    r = requests.post(
        INSTAGRAM_TOKEN_URL,
        data={
            "client_id": app_id,
            "client_secret": secret,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
            "code": code,
        },
        timeout=30,
    )
    data = r.json()
    if r.status_code != 200:
        logger.warning("Instagram native token exchange failed: %s", data)
        err = data.get("error_message") or data.get("error", {})
        if isinstance(err, dict):
            err = err.get("message", data)
        raise ValueError(str(err) if err else r.text)
    token = data.get("access_token")
    uid = data.get("user_id")
    if not token or uid is None:
        raise ValueError("Unexpected Instagram token response shape")
    return str(token), str(uid)


def exchange_instagram_short_for_long_lived(short_lived_user_token: str) -> str:
    """Long-lived Instagram user token (graph.instagram.com)."""
    secret = (settings.INSTAGRAM_CLIENT_SECRET or "").strip()
    r = requests.get(
        f"{INSTAGRAM_GRAPH}/access_token",
        params={
            "grant_type": "ig_exchange_token",
            "client_secret": secret,
            "access_token": short_lived_user_token,
        },
        timeout=30,
    )
    data = r.json()
    if r.status_code != 200:
        logger.warning("Instagram long-lived exchange failed: %s", data)
        raise ValueError(
            data.get("error", {}).get("message", r.text) if isinstance(data, dict) else r.text
        )
    return str(data.get("access_token") or short_lived_user_token)


def fetch_instagram_username(ig_user_id: str, access_token: str) -> str:
    ver = graph_version()
    r = requests.get(
        f"{INSTAGRAM_GRAPH}/{ver}/me",
        params={"fields": "id,username", "access_token": access_token},
        timeout=30,
    )
    data = r.json() if r.content else {}
    if r.status_code == 200 and data.get("username"):
        return str(data["username"])
    r2 = requests.get(
        f"{INSTAGRAM_GRAPH}/{ver}/{ig_user_id}",
        params={"fields": "username", "access_token": access_token},
        timeout=30,
    )
    data2 = r2.json() if r2.content else {}
    if r2.status_code == 200 and data2.get("username"):
        return str(data2["username"])
    logger.warning("Could not read Instagram username: %s / %s", data, data2)
    return "Instagram"


def complete_instagram_native_oauth(code: str) -> tuple[str, str, str]:
    """Returns (long_lived_token, ig_user_id, username) for DB."""
    short, uid = exchange_instagram_native_code(code)
    long_t = exchange_instagram_short_for_long_lived(short)
    username = fetch_instagram_username(uid, long_t)
    return long_t, uid, username


def exchange_code_for_short_lived_token(code: str) -> str:
    redirect_uri = get_callback_redirect_uri()
    app_id = (settings.INSTAGRAM_CLIENT_ID or "").strip()
    secret = (settings.INSTAGRAM_CLIENT_SECRET or "").strip()
    if not secret:
        raise ValueError("INSTAGRAM_CLIENT_SECRET is not set.")
    ver = graph_version()
    url = f"https://graph.facebook.com/{ver}/oauth/access_token"
    r = requests.get(
        url,
        params={
            "client_id": app_id,
            "redirect_uri": redirect_uri,
            "client_secret": secret,
            "code": code,
        },
        timeout=30,
    )
    data = r.json()
    if r.status_code != 200:
        logger.warning("Facebook token exchange failed: %s", data)
        raise ValueError(data.get("error", {}).get("message", r.text) if isinstance(data, dict) else r.text)
    token = data.get("access_token")
    if not token:
        raise ValueError("No access_token in Facebook response")
    return token


def exchange_for_long_lived_user_token(short_lived_token: str) -> str:
    app_id = (settings.INSTAGRAM_CLIENT_ID or "").strip()
    secret = (settings.INSTAGRAM_CLIENT_SECRET or "").strip()
    ver = graph_version()
    url = f"https://graph.facebook.com/{ver}/oauth/access_token"
    r = requests.get(
        url,
        params={
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": secret,
            "fb_exchange_token": short_lived_token,
        },
        timeout=30,
    )
    data = r.json()
    if r.status_code != 200:
        logger.warning("Long-lived token exchange failed: %s", data)
        raise ValueError(data.get("error", {}).get("message", r.text) if isinstance(data, dict) else r.text)
    token = data.get("access_token")
    return token or short_lived_token


def fetch_instagram_connection(user_access_token: str) -> tuple[str, str, str]:
    """
    Find a Facebook Page with a linked Instagram Business account.
    Returns (page_access_token, instagram_user_id, instagram_username).
    """
    ver = graph_version()
    r = requests.get(
        f"https://graph.facebook.com/{ver}/me/accounts",
        params={
            "fields": "name,access_token,instagram_business_account{id,username}",
            "access_token": user_access_token,
        },
        timeout=30,
    )
    data = r.json()
    if r.status_code != 200:
        logger.warning("me/accounts failed: %s", data)
        raise ValueError(
            data.get("error", {}).get("message", r.text) if isinstance(data, dict) else r.text
        )

    pages = data.get("data") or []
    for page in pages:
        ig = page.get("instagram_business_account") or {}
        ig_id = ig.get("id")
        username = ig.get("username") or page.get("name") or "instagram"
        page_token = page.get("access_token")
        if ig_id and page_token:
            return str(page_token), str(ig_id), str(username)

    raise ValueError(
        "No Facebook Page with a linked Instagram professional account was found for this user. "
        "Link IG to a Page in Meta Business Suite, then try again."
    )


def safe_decode_state(state: str | None) -> dict[str, Any] | None:
    if not state:
        return None
    try:
        return decode_oauth_state(state)
    except (JWTError, ValueError) as e:
        logger.warning("Invalid OAuth state: %s", e)
        return None
