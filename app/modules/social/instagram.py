import logging
import uuid
from typing import Any, Dict, Optional

import requests

from app.config import settings

logger = logging.getLogger(__name__)

_REQUEST_TIMEOUT = (5.0, 60.0)


class InstagramApiError(Exception):
    """Graph API failure for Instagram publishing; used for worker execution logs."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        response_text: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response_text = (response_text or "")[:4000]


def account_uses_instagram_native_graph(extra_data: dict | None) -> bool:
    """True when account was connected via instagram.com OAuth (graph.instagram.com tokens)."""
    if not extra_data or not isinstance(extra_data, dict):
        return False
    return str(extra_data.get("source") or "").strip().lower() == "instagram_native_oauth"


def validate_instagram_auto_publish_supported(extra_data: dict | None) -> None:
    """
    Automatic publishing supports **single image + caption** feed posts only.

    Reject explicit requests for other shapes so the worker fails fast with a clear message.
    """
    if not extra_data or not isinstance(extra_data, dict):
        return
    mt = str(extra_data.get("media_type") or extra_data.get("type") or "").strip().upper()
    if mt in ("VIDEO", "REELS", "STORIES", "CAROUSEL", "CAROUSEL_ALBUM"):
        raise InstagramApiError(
            f"Automatic Instagram publishing does not support media_type={mt}. "
            "Only a single business feed photo + caption is implemented (upload_image / ai_image with "
            "a public https image_url, or INSTAGRAM_FALLBACK_IMAGE_URL for non-image posts in test).",
            status_code=None,
        )
    if extra_data.get("carousel_children") or extra_data.get("children"):
        raise InstagramApiError(
            "Carousel / multi-image posts are not supported for automatic publishing.",
            status_code=None,
        )
    if extra_data.get("video_url"):
        raise InstagramApiError(
            "Video URLs are not supported for automatic publishing; use image_url only.",
            status_code=None,
        )


def _graph_root(use_instagram_host: bool) -> str:
    ver = (settings.FACEBOOK_GRAPH_API_VERSION or "v21.0").strip().lstrip("/")
    if not ver.startswith("v"):
        ver = f"v{ver}"
    if use_instagram_host:
        return f"https://graph.instagram.com/{ver}"
    return f"https://graph.facebook.com/{ver}"


def _raise_graph_error(response: requests.Response, context: str) -> None:
    text = response.text or ""
    msg = text[:800]
    code: int | None = None
    subcode: int | None = None
    try:
        data = response.json()
        err = data.get("error")
        if isinstance(err, dict):
            msg = str(err.get("message") or msg)[:800]
            code = err.get("code")
            subcode = err.get("error_subcode")
    except Exception:
        pass
    hint = ""
    low = msg.lower()
    if response.status_code in (400, 403) and (
        "oauth" in low
        or "access token" in low
        or "permission" in low
        or "application request limit" in low
        or code in (190, 200)
    ):
        hint = (
            " Check Meta app mode (Development vs Live), Instagram product permissions, "
            "and Advanced Access / App Review for instagram_content_publish (Facebook flow) "
            "or instagram_business_content_publish (Instagram Login)."
        )
    raise InstagramApiError(
        f"{context} (HTTP {response.status_code}): {msg}{hint}",
        status_code=response.status_code,
        response_text=text,
    )


class InstagramClient:
    """Instagram Content Publishing: single-image feed posts via Graph API."""

    def __init__(self, access_token: str, account_id: str, *, use_instagram_graph_host: bool = False):
        self.access_token = access_token
        self.account_id = account_id
        self._use_ig_host = use_instagram_graph_host
        self.base_url = _graph_root(use_instagram_graph_host)

    def post_content(
        self,
        content: str,
        image_url: str | None = None,
        *,
        extra_data: dict | None = None,
    ) -> Dict[str, Any]:
        """
        Create a **single photo** container and publish it (feed post).

        Requires a publicly reachable image_url (JPEG/PNG) unless INSTAGRAM_FALLBACK_IMAGE_URL
        is set or INSTAGRAM_PUBLISH_TEST_MODE is enabled.
        """
        validate_instagram_auto_publish_supported(extra_data)

        if settings.INSTAGRAM_PUBLISH_TEST_MODE:
            fake_id = f"ig_test_{uuid.uuid4().hex[:12]}"
            logger.info("INSTAGRAM_PUBLISH_TEST_MODE enabled; returning simulated publish id %s", fake_id)
            return {
                "post_id": fake_id,
                "platform": "instagram",
                "status": "published",
                "http_status": 200,
                "test_mode": True,
            }

        resolved_url = (image_url or "").strip()
        if not resolved_url:
            fallback = (settings.INSTAGRAM_FALLBACK_IMAGE_URL or "").strip()
            if fallback:
                resolved_url = fallback
            elif (settings.ENVIRONMENT or "").lower() != "production":
                resolved_url = "https://via.placeholder.com/1080x1080"
                logger.warning(
                    "Using placeholder image for Instagram (non-production). "
                    "Set INSTAGRAM_FALLBACK_IMAGE_URL on VPS/production."
                )
            else:
                raise InstagramApiError(
                    "Instagram feed publishing requires a public image URL: set post extra_data.image_url "
                    "or configure INSTAGRAM_FALLBACK_IMAGE_URL for posts without an image.",
                    status_code=None,
                )

        form_body = {
            "image_url": resolved_url,
            "caption": content or "",
            "access_token": self.access_token,
        }

        container_response = requests.post(
            f"{self.base_url}/{self.account_id}/media",
            data=form_body,
            timeout=_REQUEST_TIMEOUT,
        )

        if container_response.status_code != 200:
            _raise_graph_error(container_response, "Instagram media container")

        creation_id = container_response.json().get("id")
        if not creation_id:
            raise InstagramApiError(
                "Instagram media response missing id",
                status_code=container_response.status_code,
                response_text=container_response.text,
            )

        publish_response = requests.post(
            f"{self.base_url}/{self.account_id}/media_publish",
            data={
                "creation_id": creation_id,
                "access_token": self.access_token,
            },
            timeout=_REQUEST_TIMEOUT,
        )

        if publish_response.status_code != 200:
            _raise_graph_error(publish_response, "Instagram media_publish")

        body = publish_response.json() if publish_response.content else {}
        post_id = body.get("id")
        if not post_id:
            logger.warning("Instagram publish success but missing id in body: %s", body)

        return {
            "post_id": post_id,
            "platform": "instagram",
            "status": "published",
            "http_status": publish_response.status_code,
        }

    def validate_token(self) -> bool:
        """Lightweight token check (Graph /me or IG user)."""
        r = requests.get(
            f"{self.base_url}/{self.account_id}",
            params={"fields": "id,username", "access_token": self.access_token},
            timeout=_REQUEST_TIMEOUT,
        )
        return r.status_code == 200
