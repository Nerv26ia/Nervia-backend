"""Public routes (no auth) required by Instagram Graph to fetch image_url."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response, status

from app.modules.posts.media_service import read_post_media_bytes

router = APIRouter(tags=["public"])


@router.get("/post-media/{token}")
def get_post_media(token: str) -> Response:
    data = read_post_media_bytes(token)
    if not data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    body, mime = data
    return Response(
        content=body,
        media_type=mime,
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )
