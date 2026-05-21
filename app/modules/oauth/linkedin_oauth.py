"""LinkedIn OAuth helpers (authorization URL + callback exchange)."""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import quote_plus

import requests
from jose import JWTError, jwt

from app.config import effective_linkedin_oauth_callback_url, settings

logger = logging.getLogger(__name__)

STATE_TYP = "li_oauth"
LINKEDIN_AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
LINKEDIN_TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
LINKEDIN_USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
LINKEDIN_ME_URL = "https://api.linkedin.com/v2/me"


def get_callback_redirect_uri() -> str:
    """
    When using APP_PUBLIC_API_URL, set it to the site origin only (e.g. https://app.nervia.io);
    this helper appends /api/oauth/linkedin/callback — do not include /api in the env value.
    """
    u = effective_linkedin_oauth_callback_url()
    if u:
        return u
    raise ValueError(
        "Set LINKEDIN_OAUTH_REDIRECT_URI or APP_PUBLIC_API_URL so the LinkedIn callback URL is known."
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


def safe_decode_state(state: str | None) -> dict[str, Any] | None:
    if not state:
        return None
    try:
        return decode_oauth_state(state)
    except (JWTError, ValueError) as exc:
        logger.warning("Invalid LinkedIn OAuth state: %s", exc)
        return None


def build_authorize_url(state: str) -> str:
    client_id = (settings.LINKEDIN_CLIENT_ID or "").strip()
    if not client_id:
        raise ValueError("LINKEDIN_CLIENT_ID is not set.")
    redirect_uri = get_callback_redirect_uri()
    scopes = (settings.LINKEDIN_OAUTH_SCOPES or "").strip() or "openid profile w_member_social"
    query = (
        f"response_type=code"
        f"&client_id={quote_plus(client_id)}"
        f"&redirect_uri={quote_plus(redirect_uri)}"
        f"&state={quote_plus(state)}"
        f"&scope={quote_plus(scopes)}"
    )
    return f"{LINKEDIN_AUTH_URL}?{query}"


def exchange_code_for_token(code: str) -> dict[str, Any]:
    client_id = (settings.LINKEDIN_CLIENT_ID or "").strip()
    client_secret = (settings.LINKEDIN_CLIENT_SECRET or "").strip()
    if not client_id or not client_secret:
        raise ValueError("LINKEDIN_CLIENT_ID / LINKEDIN_CLIENT_SECRET are required.")
    redirect_uri = get_callback_redirect_uri()
    response = requests.post(
        LINKEDIN_TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "client_secret": client_secret,
        },
        timeout=30,
    )
    data = response.json() if response.content else {}
    if response.status_code != 200:
        detail = data.get("error_description") or data.get("error") or str(data) or response.text
        raise ValueError(f"LinkedIn token exchange failed: {detail}")
    token = data.get("access_token")
    if not token:
        raise ValueError("LinkedIn token exchange returned no access_token.")
    return data


def fetch_profile(access_token: str) -> tuple[str, str]:
    """Returns (person_id, display_name)."""
    headers = {"Authorization": f"Bearer {access_token}"}

    # Prefer OpenID userinfo when available.
    response = requests.get(LINKEDIN_USERINFO_URL, headers=headers, timeout=30)
    if response.status_code == 200:
        data = response.json() if response.content else {}
        sub = str(data.get("sub") or "").strip()
        if sub:
            display = str(
                data.get("name")
                or data.get("given_name")
                or data.get("localizedFirstName")
                or "LinkedIn"
            )
            return sub, display

    # Fallback to legacy /me endpoint.
    fallback = requests.get(LINKEDIN_ME_URL, headers=headers, timeout=30)
    if fallback.status_code != 200:
        raise ValueError(f"LinkedIn profile fetch failed: {fallback.text}")
    fdata = fallback.json() if fallback.content else {}
    person_id = str(fdata.get("id") or "").strip()
    if not person_id:
        raise ValueError("LinkedIn profile response missing id.")
    display_name = str(
        fdata.get("localizedFirstName")
        or fdata.get("firstName", {}).get("localized", {}).get("en_US")
        or "LinkedIn"
    )
    return person_id, display_name
