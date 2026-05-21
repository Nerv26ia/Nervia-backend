from __future__ import annotations

from typing import Optional

from app.modules.social.instagram import InstagramClient
from app.modules.social.publishers.base import PublishResult


class InstagramPublisher:
    """Production-oriented wrapper around Instagram Graph publishing."""

    def __init__(
        self,
        access_token: str,
        ig_account_id: str,
        *,
        use_instagram_graph_host: bool = False,
    ):
        self._client = InstagramClient(
            access_token,
            ig_account_id,
            use_instagram_graph_host=use_instagram_graph_host,
        )

    def publish_image_caption(
        self,
        caption: str,
        image_url: Optional[str],
        *,
        extra_data: dict | None = None,
    ) -> PublishResult:
        data = self._client.post_content(caption, image_url, extra_data=extra_data)
        return PublishResult(
            external_post_id=data.get("post_id"),
            raw=dict(data),
            http_status=int(data.get("http_status") or 200),
        )
