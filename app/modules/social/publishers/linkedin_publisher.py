from __future__ import annotations

from typing import Optional

from app.modules.posts.media_service import sniff_image_content_type
from app.modules.social.linkedin import LinkedInClient
from app.modules.social.publishers.base import PublishResult


class LinkedInPublisher:
    """Production-oriented wrapper around LinkedInClient for Milestone 4."""

    def __init__(self, access_token: str):
        self._client = LinkedInClient(access_token)

    def publish_text(self, content: str, account_id: Optional[str] = None) -> PublishResult:
        data = self._client.post_content(content, account_id)
        return PublishResult(
            external_post_id=data.get("post_id"),
            raw=dict(data),
            http_status=int(data.get("http_status") or 201),
        )

    def publish_text_or_image(
        self,
        content: str,
        account_id: Optional[str] = None,
        *,
        image_bytes: Optional[bytes] = None,
        image_mime: Optional[str] = None,
    ) -> PublishResult:
        # Require non-empty bytes; MIME can be wrong/missing from HTTP headers (e.g. octet-stream)
        # and would previously skip the image branch entirely.
        if image_bytes and len(image_bytes) > 0:
            mime = (image_mime or "").strip().lower()
            if mime not in ("image/jpeg", "image/jpg", "image/png", "image/webp"):
                sniffed = sniff_image_content_type(image_bytes)
                mime = sniffed or "image/jpeg"
            data = self._client.post_image_ugc(
                content,
                account_id,
                image_bytes,
                mime,
            )
            return PublishResult(
                external_post_id=data.get("post_id"),
                raw=dict(data),
                http_status=int(data.get("http_status") or 201),
            )
        return self.publish_text(content, account_id)
