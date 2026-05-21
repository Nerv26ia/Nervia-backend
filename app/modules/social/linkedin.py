import logging
from typing import Any, Dict, Optional

import requests

from app.config import settings

logger = logging.getLogger(__name__)

_REQUEST_TIMEOUT = (5.0, 45.0)  # connect, read — safe for VPS / slow networks

# Versioned REST gateway (Images + Posts). Legacy v2 ugcPosts image path is deprecated for new uploads.
_LINKEDIN_REST_BASE = "https://app.linkedin.com/rest"


def _restli_id_from_response(response: requests.Response) -> Optional[str]:
    for key, value in response.headers.items():
        if key.lower() == "x-restli-id" and value:
            return str(value).strip()
    return None


def _normalize_linkedin_binary_content_type(image_content_type: str) -> str:
    ct = (image_content_type or "image/jpeg").split(";")[0].strip().lower()
    if ct == "image/jpg":
        return "image/jpeg"
    if ct in ("image/jpeg", "image/png", "image/gif", "image/webp"):
        return ct
    return "image/jpeg"


class LinkedInApiError(Exception):
    """Raised when LinkedIn REST returns an error; carries HTTP details for worker logs."""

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


def _linkedin_author_urn(account_id: Optional[str], me_person_id: str) -> str:
    """
    Resolve ugcPosts author URN. If account_id is empty, post as the token's member (/me).

    If account_id is a full urn:li:person: or urn:li:organization:, use it.

    If it is digits-only and **not** the same id as /me, treat as organization ID (company page).

    Otherwise build urn:li:person:{fragment} (OAuth may store the same numeric id as /me — do not
    mis-classify that as an organization).
    """
    me = str(me_person_id).strip()
    if not account_id or not str(account_id).strip():
        return f"urn:li:person:{me}"
    aid = str(account_id).strip()
    lower = aid.lower()
    if lower.startswith("urn:li:person:") or lower.startswith("urn:li:organization:"):
        return aid
    if aid == me:
        return f"urn:li:person:{me}"
    if aid.isdigit():
        return f"urn:li:organization:{aid}"
    return f"urn:li:person:{aid}"


def _linkedin_headers(access_token: str) -> Dict[str, str]:
    ver = (getattr(settings, "LINKEDIN_API_VERSION", None) or "202411").strip()
    return {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "X-Restli-Protocol-Version": "2.0.0",
        "LinkedIn-Version": ver,
    }


class LinkedInClient:
    """LinkedIn API client for posting content (UGC text posts via /v2/ugcPosts)."""

    def __init__(self, access_token: str):
        self.access_token = access_token
        self.base_url = "https://api.linkedin.com/v2"

    def _resolve_member_id(self, headers: Dict[str, str]) -> str:
        """
        Resolve current member id.

        Tokens minted with OpenID scopes may not have permission for /v2/me, but /v2/userinfo
        still returns "sub" (member id). Try userinfo first, then fallback to /me.
        """
        userinfo_response = requests.get(
            f"{self.base_url}/userinfo",
            headers=headers,
            timeout=_REQUEST_TIMEOUT,
        )
        if userinfo_response.status_code == 200:
            userinfo = userinfo_response.json() if userinfo_response.content else {}
            sub = str(userinfo.get("sub") or "").strip()
            if sub:
                return sub

        profile_response = requests.get(
            f"{self.base_url}/me",
            headers=headers,
            timeout=_REQUEST_TIMEOUT,
        )

        if profile_response.status_code != 200:
            raise LinkedInApiError(
                f"Failed to get LinkedIn profile: {profile_response.text[:500]}",
                status_code=profile_response.status_code,
                response_text=profile_response.text,
            )

        me_person_id = profile_response.json().get("id")
        if not me_person_id:
            raise LinkedInApiError("LinkedIn /me response missing id", status_code=profile_response.status_code)
        return str(me_person_id)

    def post_content(self, content: str, account_id: str = None) -> Dict[str, Any]:
        """
        Post a text-only share (shareMediaCategory NONE) as the token member or a chosen target.

        Requires OAuth scope including w_member_social (see LINKEDIN_OAUTH_SCOPES).
        """
        headers = _linkedin_headers(self.access_token)
        me_person_id = self._resolve_member_id(headers)
        author = _linkedin_author_urn(account_id, me_person_id)
        
        # Create share
        share_data = {
            "author": author,
            "lifecycleState": "PUBLISHED",
            "specificContent": {
                "com.linkedin.ugc.ShareContent": {
                    "shareCommentary": {
                        "text": content
                    },
                    "shareMediaCategory": "NONE"
                }
            },
            "visibility": {
                "com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"
            }
        }
        
        response = requests.post(
            f"{self.base_url}/ugcPosts",
            headers=headers,
            json=share_data,
            timeout=_REQUEST_TIMEOUT,
        )

        if response.status_code not in (200, 201):
            raise LinkedInApiError(
                f"LinkedIn ugcPosts failed: {response.text[:800]}",
                status_code=response.status_code,
                response_text=response.text,
            )

        body = response.json() if response.content else {}
        post_id = body.get("id")
        if not post_id:
            logger.warning("LinkedIn ugcPosts success but no id in body: %s", body)

        return {
            "post_id": post_id,
            "platform": "linkedin",
            "status": "published",
            "http_status": response.status_code,
        }

    def _flatten_linkedin_upload_headers(self, raw: Any) -> Dict[str, str]:
        if raw is None:
            return {}
        if isinstance(raw, dict):
            return {str(k): str(v) for k, v in raw.items()}
        if isinstance(raw, list):
            out: Dict[str, str] = {}
            for item in raw:
                if isinstance(item, dict) and "name" in item and "value" in item:
                    out[str(item["name"])] = str(item["value"])
            return out
        return {}

    def _post_image_via_legacy_assets_and_ugc(
        self,
        headers: Dict[str, str],
        author: str,
        content: str,
        image_bytes: bytes,
        image_content_type: str,
    ) -> Dict[str, Any]:
        """
        Legacy: /v2/assets registerUpload + /v2/ugcPosts IMAGE (digitalmediaAsset).
        Fallback when REST ``/rest/images`` initializeUpload is not available.
        """
        register_payload = {
            "registerUploadRequest": {
                "recipes": ["urn:li:digitalmediaRecipe:feedshare-image"],
                "owner": author,
                "serviceRelationships": [
                    {
                        "relationshipType": "OWNER",
                        "identifier": "urn:li:userGeneratedContent",
                    }
                ],
            }
        }

        reg = requests.post(
            f"{self.base_url}/assets?action=registerUpload",
            headers=headers,
            json=register_payload,
            timeout=_REQUEST_TIMEOUT,
        )
        if reg.status_code not in (200, 201):
            raise LinkedInApiError(
                f"LinkedIn registerUpload failed: {reg.text[:800]}",
                status_code=reg.status_code,
                response_text=reg.text,
            )
        reg_body = reg.json() if reg.content else {}
        val = reg_body.get("value") if isinstance(reg_body, dict) else None
        if not isinstance(val, dict):
            val = reg_body if isinstance(reg_body, dict) else {}

        upload_block = val.get("uploadMechanism") or {}
        if isinstance(upload_block, dict):
            http_req = upload_block.get(
                "com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest", {}
            )
        else:
            http_req = {}
        if not isinstance(http_req, dict):
            http_req = {}

        upload_url = str(http_req.get("uploadUrl") or "").strip()
        if not upload_url:
            raise LinkedInApiError(
                "LinkedIn registerUpload response missing uploadUrl",
                status_code=reg.status_code,
                response_text=reg.text,
            )

        asset = val.get("asset")
        if not asset or not isinstance(asset, str):
            raise LinkedInApiError(
                "LinkedIn registerUpload response missing asset URN",
                status_code=reg.status_code,
                response_text=reg.text,
            )

        upload_headers = self._flatten_linkedin_upload_headers(http_req.get("headers"))
        ct = _normalize_linkedin_binary_content_type(image_content_type)
        up_headers: Dict[str, str] = {
            **upload_headers,
            "Content-Type": ct,
            "Authorization": f"Bearer {self.access_token}",
        }

        upload_resp = requests.request(
            "PUT",
            upload_url,
            headers=up_headers,
            data=image_bytes,
            timeout=_REQUEST_TIMEOUT,
        )
        if upload_resp.status_code not in (200, 201, 204):
            upload_resp = requests.post(
                upload_url,
                headers=up_headers,
                data=image_bytes,
                timeout=_REQUEST_TIMEOUT,
            )
        if upload_resp.status_code not in (200, 201, 204):
            raise LinkedInApiError(
                f"LinkedIn image binary upload failed: {upload_resp.text[:800]}",
                status_code=upload_resp.status_code,
                response_text=upload_resp.text,
            )

        share_data = {
            "author": author,
            "lifecycleState": "PUBLISHED",
            "specificContent": {
                "com.linkedin.ugc.ShareContent": {
                    "shareCommentary": {"text": content},
                    "shareMediaCategory": "IMAGE",
                    "media": [
                        {
                            "status": "READY",
                            "media": asset,
                        }
                    ],
                }
            },
            "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"},
        }

        response = requests.post(
            f"{self.base_url}/ugcPosts",
            headers=headers,
            json=share_data,
            timeout=_REQUEST_TIMEOUT,
        )

        if response.status_code not in (200, 201):
            raise LinkedInApiError(
                f"LinkedIn ugcPosts (image) failed: {response.text[:800]}",
                status_code=response.status_code,
                response_text=response.text,
            )

        body = response.json() if response.content else {}
        post_id = body.get("id")
        if not post_id:
            logger.warning("LinkedIn ugcPosts (image) success but no id in body: %s", body)

        return {
            "post_id": post_id,
            "platform": "linkedin",
            "status": "published",
            "http_status": response.status_code,
        }

    def post_image_ugc(
        self,
        content: str,
        account_id: Optional[str],
        image_bytes: bytes,
        image_content_type: str = "image/jpeg",
    ) -> Dict[str, Any]:
        """
        Single-image feed post.

        Uses LinkedIn REST ``/rest/images?action=initializeUpload`` + binary upload + ``POST /rest/posts``
        (``urn:li:image:…``). Microsoft documents the legacy v2 Assets + ugcPosts image path as superseded.

        If initializeUpload is rejected before upload, falls back to legacy v2/assets + ugcPosts.
        """
        if not image_bytes:
            raise LinkedInApiError("LinkedIn image post requires non-empty image bytes", status_code=None)

        headers = _linkedin_headers(self.access_token)
        me_person_id = self._resolve_member_id(headers)
        author = _linkedin_author_urn(account_id, me_person_id)

        init = requests.post(
            f"{_LINKEDIN_REST_BASE}/images?action=initializeUpload",
            headers=headers,
            json={"initializeUploadRequest": {"owner": author}},
            timeout=_REQUEST_TIMEOUT,
        )
        if init.status_code not in (200, 201):
            logger.warning(
                "LinkedIn REST images initializeUpload HTTP %s; using legacy v2/assets+ugcPosts. %s",
                init.status_code,
                (init.text or "")[:500],
            )
            return self._post_image_via_legacy_assets_and_ugc(
                headers, author, content, image_bytes, image_content_type
            )

        init_body = init.json() if init.content else {}
        val = init_body.get("value") if isinstance(init_body, dict) else None
        if not isinstance(val, dict):
            val = {}
        upload_url = str(val.get("uploadUrl") or "").strip()
        image_urn = str(val.get("image") or "").strip()
        if not upload_url or not image_urn:
            logger.warning(
                "LinkedIn initializeUpload missing uploadUrl/image; using legacy. keys=%s",
                list(init_body.keys()) if isinstance(init_body, dict) else type(init_body),
            )
            return self._post_image_via_legacy_assets_and_ugc(
                headers, author, content, image_bytes, image_content_type
            )

        ct = _normalize_linkedin_binary_content_type(image_content_type)
        up_headers: Dict[str, str] = {
            "Content-Type": ct,
            "Authorization": f"Bearer {self.access_token}",
        }
        upload_resp = requests.put(
            upload_url,
            headers=up_headers,
            data=image_bytes,
            timeout=_REQUEST_TIMEOUT,
        )
        if upload_resp.status_code not in (200, 201, 204):
            upload_resp = requests.post(
                upload_url,
                headers=up_headers,
                data=image_bytes,
                timeout=_REQUEST_TIMEOUT,
            )
        if upload_resp.status_code not in (200, 201, 204):
            raise LinkedInApiError(
                f"[LinkedIn image upload URL] HTTP {upload_resp.status_code}: {upload_resp.text[:1200]}",
                status_code=upload_resp.status_code,
                response_text=upload_resp.text,
            )

        alt = (content or "").strip()[:4086] or "Image"
        post_body: Dict[str, Any] = {
            "author": author,
            "commentary": content or "",
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "content": {
                "media": {
                    "id": image_urn,
                    "altText": alt,
                }
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }

        response = requests.post(
            f"{_LINKEDIN_REST_BASE}/posts",
            headers=headers,
            json=post_body,
            timeout=_REQUEST_TIMEOUT,
        )
        if response.status_code not in (200, 201):
            raise LinkedInApiError(
                f"[LinkedIn REST POST /rest/posts] HTTP {response.status_code}: {response.text[:1200]}",
                status_code=response.status_code,
                response_text=response.text,
            )

        post_id = _restli_id_from_response(response)
        if not post_id and response.content:
            try:
                body = response.json()
                if isinstance(body, dict):
                    post_id = body.get("id")
            except Exception:
                pass
        if not post_id:
            logger.warning(
                "LinkedIn REST posts success but no x-restli-id / id: headers=%s body=%s",
                dict(response.headers),
                (response.text or "")[:500],
            )

        return {
            "post_id": post_id,
            "platform": "linkedin",
            "status": "published",
            "http_status": response.status_code,
        }

    def validate_token(self) -> bool:
        """Validate LinkedIn access token."""
        headers = _linkedin_headers(self.access_token)
        try:
            _ = self._resolve_member_id(headers)
            return True
        except LinkedInApiError:
            return False
