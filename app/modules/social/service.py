from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, List, Optional

from app.modules.publishing.execution_audit import (
    insert_publication_execution_log,
    next_attempt_number_for_post,
)
from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.modules.campaigns.models import Campaign, Post, PostStatus
from app.modules.campaigns.service import CampaignService
from app.modules.publishing.campaign_service import CampaignPublishingService
from app.modules.social.models import OAuthConnection, PlatformType, SocialAccount
from app.modules.social.schemas import SocialAccountCreate, SocialAccountUpdate
from app.modules.social.instagram import InstagramApiError, InstagramClient, account_uses_instagram_native_graph
from app.modules.social.linkedin import LinkedInApiError
from app.modules.social.publishers.linkedin_publisher import LinkedInPublisher
from app.modules.posts.post_media_state import post_extra_data_for_publish, post_needs_image_for_post
from app.modules.posts.scheduled_publish_media import (
    scheduled_publish_validate_media_for_platform,
    worker_compose_publish_caption,
)
from app.modules.social.instagram_publish_prepare import (
    instagram_publish_audit_context,
    instagram_require_graph_image_url,
)
from app.modules.social.linkedin_publish_prepare import (
    linkedin_resolve_image_bytes_for_ugc,
    linkedin_ugc_audit_context,
)
from app.utils.token_crypto import decrypt_str, encrypt_str

logger = logging.getLogger(__name__)


class SocialService:
    @staticmethod
    def _record_manual_publish_attempt(
        db: Session,
        *,
        tenant_id: str,
        post: Post,
        account: SocialAccount,
        campaign: Campaign,
        attempt_no: int,
        started: datetime,
        finished: datetime,
        http_status: Optional[int],
        external_publication_id: Optional[str],
        error_code: Optional[str],
        error_detail: Optional[str],
        result: str,
        audit_extra: Optional[dict[str, Any]] = None,
    ) -> None:
        insert_publication_execution_log(
            db,
            tenant_id=tenant_id,
            scheduled_publication_task_id=None,
            post_id=str(post.id),
            attempt_number=attempt_no,
            started_at=started,
            finished_at=finished,
            http_status=http_status,
            external_publication_id=external_publication_id,
            error_code=error_code,
            error_detail=error_detail,
            publish_source="manual_api",
            result=result,
            task=None,
            post=post,
            account=account,
            campaign=campaign,
            extra=audit_extra,
        )

    @staticmethod
    def _commit_manual_publish(db: Session, campaign: Campaign) -> None:
        try:
            CampaignService.sync_campaign_aggregate_publish_status(db, str(campaign.id))
        except Exception:
            logger.exception(
                "sync_campaign_aggregate_publish_status failed (campaign_id=%s)",
                campaign.id,
            )
        db.commit()

    @staticmethod
    def assert_client_in_tenant(db: Session, client_id: str, tenant_id: str) -> None:
        """404 if the client does not exist or is not under this tenant (via agency)."""
        from app.modules.agencies.models import Agency
        from app.modules.clients.models import Client

        row = (
            db.query(Client.id)
            .join(Agency, Client.agency_id == Agency.id)
            .filter(Client.id == client_id, Agency.tenant_id == tenant_id)
            .first()
        )
        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Client not found",
            )

    @staticmethod
    def _upsert_oauth_connection(
        db: Session,
        account: SocialAccount,
        *,
        access_token: str,
        refresh_token: Optional[str],
        token_expires_at: Optional[datetime],
        scopes: Optional[list[str]],
        provider: str,
    ) -> None:
        existing = (
            db.query(OAuthConnection)
            .filter(OAuthConnection.social_account_id == account.id)
            .first()
        )
        enc_access = encrypt_str(access_token)
        enc_refresh = encrypt_str(refresh_token) if refresh_token else None
        if existing:
            existing.provider = provider
            existing.encrypted_access_token = enc_access
            existing.encrypted_refresh_token = enc_refresh
            existing.access_expires_at = token_expires_at
            existing.scopes = scopes or existing.scopes
            existing.revoked_at = None
            return
        oauth = OAuthConnection(
            id=str(uuid.uuid4()),
            tenant_id=account.tenant_id,
            social_account_id=account.id,
            provider=provider,
            encrypted_access_token=enc_access,
            encrypted_refresh_token=enc_refresh,
            access_expires_at=token_expires_at,
            scopes=scopes,
        )
        db.add(oauth)

    @staticmethod
    def _find_existing_account(
        db: Session,
        *,
        tenant_id: str,
        client_id: str,
        platform: PlatformType,
        account_id: Optional[str],
    ) -> Optional[SocialAccount]:
        q = db.query(SocialAccount).filter(
            SocialAccount.tenant_id == tenant_id,
            SocialAccount.client_id == client_id,
            SocialAccount.platform == platform,
        )
        if account_id:
            q = q.filter(SocialAccount.account_id == account_id)
        return q.order_by(SocialAccount.created_at.desc()).first()

    @staticmethod
    def get_plaintext_access_token(db: Session, account: SocialAccount) -> str:
        """Prefer OAuthConnection ciphertext; fall back to legacy SocialAccount columns."""
        conn = (
            db.query(OAuthConnection)
            .filter(
                OAuthConnection.social_account_id == account.id,
                OAuthConnection.revoked_at.is_(None),
            )
            .first()
        )
        if conn and conn.encrypted_access_token:
            expires_at = conn.access_expires_at
            if expires_at:
                # MySQL drivers can return naive datetimes even for UTC values.
                # Normalize before comparing against timezone-aware "now".
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                else:
                    expires_at = expires_at.astimezone(timezone.utc)
            if expires_at and expires_at <= datetime.now(timezone.utc):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="OAuth access token expired; reconnect account to continue publishing",
                )
            try:
                return decrypt_str(conn.encrypted_access_token)
            except ValueError:
                logger.warning("Failed to decrypt OAuth token for social account %s", account.id)
        if account.access_token:
            return account.access_token
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No valid credentials for this social account",
        )

    @staticmethod
    def create_account(
        db: Session,
        account_data: SocialAccountCreate,
        tenant_id: str,
    ) -> SocialAccount:
        """Create a social account; requires client_id (Milestone 4)."""
        if not account_data.client_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="client_id is required",
            )
        SocialService.assert_client_in_tenant(db, account_data.client_id, tenant_id)

        account = SocialService._find_existing_account(
            db,
            tenant_id=tenant_id,
            client_id=account_data.client_id,
            platform=account_data.platform,
            account_id=account_data.account_id,
        )
        if account:
            account.account_name = account_data.account_name
            account.account_id = account_data.account_id
            account.extra_data = account_data.metadata
            account.is_active = True
            account.disconnected_at = None
        else:
            # Tokens live only in OAuthConnection (encrypted). Leave legacy columns null so
            # DB backups and ORM loads never retain plaintext tokens for new accounts.
            account = SocialAccount(
                id=str(uuid.uuid4()),
                tenant_id=tenant_id,
                client_id=account_data.client_id,
                platform=account_data.platform,
                account_name=account_data.account_name,
                account_id=account_data.account_id,
                access_token=None,
                refresh_token=None,
                extra_data=account_data.metadata,
                is_active=True,
            )
            db.add(account)
            db.flush()

        SocialService._upsert_oauth_connection(
            db,
            account,
            access_token=account_data.access_token,
            refresh_token=account_data.refresh_token,
            token_expires_at=account_data.token_expires_at,
            scopes=account_data.scopes,
            provider=account_data.platform.value,
        )
        db.commit()
        db.refresh(account)
        return account

    @staticmethod
    def assign_account_to_client(
        db: Session,
        *,
        account_id: str,
        tenant_id: str,
        new_client_id: str,
    ) -> SocialAccount:
        """Move or attach a social account to a client; cleans up stale campaign links/tasks."""
        from app.modules.campaigns.models import Campaign
        from app.modules.publishing.models import CampaignSocialAccount, ScheduledPublicationTask

        account = (
            db.query(SocialAccount)
            .filter(SocialAccount.id == account_id, SocialAccount.tenant_id == tenant_id)
            .first()
        )
        if not account:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Social account not found")

        SocialService.assert_client_in_tenant(db, new_client_id, tenant_id)

        if account.client_id and str(account.client_id) == str(new_client_id):
            db.refresh(account)
            return account

        # Remove campaign destination rows for campaigns that are not for the target client
        stale_links = (
            db.query(CampaignSocialAccount)
            .join(Campaign, Campaign.id == CampaignSocialAccount.campaign_id)
            .filter(
                CampaignSocialAccount.social_account_id == account_id,
                Campaign.client_id != new_client_id,
            )
        )
        for row in stale_links.all():
            db.delete(row)

        # Drop pending work tied to this account for other clients' campaigns
        stale_tasks = (
            db.query(ScheduledPublicationTask)
            .join(Campaign, Campaign.id == ScheduledPublicationTask.campaign_id)
            .filter(
                ScheduledPublicationTask.social_account_id == account_id,
                Campaign.client_id != new_client_id,
            )
        )
        for task in stale_tasks.all():
            db.delete(task)

        account.client_id = new_client_id
        account.disconnected_at = None
        db.commit()
        db.refresh(account)
        return account

    @staticmethod
    def _get_account_for_tenant(
        db: Session,
        account_id: str,
        tenant_id: str,
    ) -> SocialAccount:
        account = (
            db.query(SocialAccount)
            .filter(SocialAccount.id == account_id, SocialAccount.tenant_id == tenant_id)
            .first()
        )
        if not account:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Social account not found")
        return account

    @staticmethod
    def get_account_by_id(db: Session, account_id: str, tenant_id: str) -> SocialAccount:
        return SocialService._get_account_for_tenant(db, account_id, tenant_id)

    @staticmethod
    def update_account(
        db: Session,
        account_id: str,
        tenant_id: str,
        data: SocialAccountUpdate,
    ) -> SocialAccount:
        updates = data.model_dump(exclude_unset=True)
        if not updates:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No fields to update",
            )

        account = SocialService._get_account_for_tenant(db, account_id, tenant_id)

        if "client_id" in updates and updates["client_id"] is not None:
            new_cid = updates["client_id"]
            if not account.client_id or str(account.client_id) != str(new_cid):
                SocialService.assign_account_to_client(
                    db,
                    account_id=account_id,
                    tenant_id=tenant_id,
                    new_client_id=new_cid,
                )
                account = SocialService._get_account_for_tenant(db, account_id, tenant_id)

        if "account_name" in updates and updates["account_name"] is not None:
            account.account_name = updates["account_name"]
        if "account_id" in updates:
            account.account_id = updates["account_id"]
        if "is_active" in updates and updates["is_active"] is not None:
            account.is_active = updates["is_active"]
            conn_oauth = (
                db.query(OAuthConnection)
                .filter(OAuthConnection.social_account_id == account.id)
                .first()
            )
            if updates["is_active"]:
                account.disconnected_at = None
                if conn_oauth:
                    conn_oauth.revoked_at = None
            else:
                account.disconnected_at = datetime.now(timezone.utc)
                if conn_oauth:
                    conn_oauth.revoked_at = datetime.now(timezone.utc)

        token_update = updates.get("access_token")
        if token_update is not None:
            if not str(token_update).strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="access_token cannot be empty when provided",
                )
            SocialService._upsert_oauth_connection(
                db,
                account,
                access_token=str(token_update).strip(),
                refresh_token=updates.get("refresh_token"),
                token_expires_at=updates.get("token_expires_at"),
                scopes=updates.get("scopes"),
                provider=account.platform.value,
            )
            if account.disconnected_at:
                account.disconnected_at = None
            account.is_active = True
            conn = (
                db.query(OAuthConnection)
                .filter(OAuthConnection.social_account_id == account.id)
                .first()
            )
            if conn:
                conn.revoked_at = None

        db.commit()
        db.refresh(account)
        return account

    @staticmethod
    def delete_account(db: Session, account_id: str, tenant_id: str) -> None:
        from app.modules.publishing.models import ScheduledPublicationTask
        from app.modules.scheduler.models import ScheduledPost

        account = SocialService._get_account_for_tenant(db, account_id, tenant_id)

        tasks = (
            db.query(ScheduledPublicationTask)
            .filter(
                ScheduledPublicationTask.social_account_id == account_id,
                ScheduledPublicationTask.tenant_id == tenant_id,
            )
            .all()
        )
        for t in tasks:
            db.delete(t)

        legacy = (
            db.query(ScheduledPost)
            .filter(
                ScheduledPost.social_account_id == account_id,
                ScheduledPost.tenant_id == tenant_id,
            )
            .all()
        )
        for s in legacy:
            db.delete(s)

        db.delete(account)
        db.commit()

    @staticmethod
    def get_accounts(
        db: Session,
        tenant_id: str,
        platform: Optional[PlatformType] = None,
        client_id: Optional[str] = None,
    ) -> List[SocialAccount]:
        q = db.query(SocialAccount).filter(SocialAccount.tenant_id == tenant_id)
        if platform:
            q = q.filter(SocialAccount.platform == platform)
        if client_id:
            q = q.filter(SocialAccount.client_id == client_id)
        return q.all()

    @staticmethod
    def get_link_workspace_accounts(
        db: Session,
        tenant_id: str,
        for_client_id: str,
        platform: Optional[PlatformType] = None,
    ) -> List[SocialAccount]:
        """
        Accounts in this tenant that are not exclusively tied to for_client_id:
        unassigned (pool) or linked to a different client (agency may re-link to for_client_id).
        Never includes rows whose client_id == for_client_id.
        """
        q = (
            db.query(SocialAccount)
            .filter(
                SocialAccount.tenant_id == tenant_id,
                or_(SocialAccount.client_id.is_(None), SocialAccount.client_id != for_client_id),
            )
        )
        if platform:
            q = q.filter(SocialAccount.platform == platform)
        return q.all()

    @staticmethod
    def publish_post(
        db: Session,
        post_id: str,
        social_account_id: str,
        tenant_id: str,
    ) -> Post:
        """Publish a single post (manual trigger). Post must be scheduled or approved_final."""
        post = (
            db.query(Post)
            .filter(
                Post.id == post_id,
                Post.tenant_id == tenant_id,
            )
            .first()
        )

        if not post:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Post not found",
            )

        if post.status == PostStatus.CANCELED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Post is cancelled; it cannot be published.",
            )
        if post.status == PostStatus.PAUSED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Post is paused; resume the publication task or unpause before publishing.",
            )
        if post.status not in (PostStatus.APPROVED_FINAL, PostStatus.SCHEDULED):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Post must be approved_final or scheduled before publishing",
            )

        campaign = CampaignPublishingService.resolve_campaign_for_post(db, tenant_id, post)
        if not campaign:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Post has no campaign; cannot validate social account ownership",
            )
        account = CampaignPublishingService._validate_social_for_campaign(
            db, campaign, social_account_id
        )

        started = datetime.now(timezone.utc)
        attempt_no = next_attempt_number_for_post(db, tenant_id, post.id)

        post.status = PostStatus.PUBLISHING
        db.flush()

        publish_audit_extra: Optional[dict[str, Any]] = None

        try:
            db.refresh(post)
        except Exception:  # pragma: no cover — defensive ORM edge cases
            logger.warning("Could not refresh post before manual publish post_id=%s", post.id)

        try:
            access = SocialService.get_plaintext_access_token(db, account)
        except HTTPException as e:
            finished = datetime.now(timezone.utc)
            SocialService._record_manual_publish_attempt(
                db,
                tenant_id=tenant_id,
                post=post,
                account=account,
                campaign=campaign,
                attempt_no=attempt_no,
                started=started,
                finished=finished,
                http_status=None,
                external_publication_id=None,
                error_code="token_error",
                error_detail=str(e.detail)[:8000] if e.detail else "token_error",
                result="failed",
            )
            post.status = PostStatus.PUBLISH_FAILED
            SocialService._commit_manual_publish(db, campaign)
            raise

        try:
            if account.platform == PlatformType.LINKEDIN:
                li_preflight = scheduled_publish_validate_media_for_platform(post, "linkedin")
                if li_preflight:
                    finished = datetime.now(timezone.utc)
                    li_audit = linkedin_ugc_audit_context(post, image_pair=None)
                    SocialService._record_manual_publish_attempt(
                        db,
                        tenant_id=tenant_id,
                        post=post,
                        account=account,
                        campaign=campaign,
                        attempt_no=attempt_no,
                        started=started,
                        finished=finished,
                        http_status=None,
                        external_publication_id=None,
                        error_code="linkedin_media_preflight",
                        error_detail=li_preflight[:8000],
                        result="failed",
                        audit_extra=li_audit,
                    )
                    post.status = PostStatus.PUBLISH_FAILED
                    SocialService._commit_manual_publish(db, campaign)
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=li_preflight,
                    )
                pub = LinkedInPublisher(access)
                img_pair = linkedin_resolve_image_bytes_for_ugc(post)
                li_audit = linkedin_ugc_audit_context(post, image_pair=img_pair)
                publish_audit_extra = li_audit
                try:
                    pr = pub.publish_text_or_image(
                        worker_compose_publish_caption(post),
                        account.account_id,
                        image_bytes=img_pair[0] if img_pair else None,
                        image_mime=img_pair[1] if img_pair else None,
                    )
                    result = {"post_id": pr.external_post_id, "http_status": pr.http_status}
                except LinkedInApiError as e:
                    finished = datetime.now(timezone.utc)
                    det = str(e)[:8000]
                    if e.response_text:
                        det = (str(e) + " | " + e.response_text)[:8000]
                    SocialService._record_manual_publish_attempt(
                        db,
                        tenant_id=tenant_id,
                        post=post,
                        account=account,
                        campaign=campaign,
                        attempt_no=attempt_no,
                        started=started,
                        finished=finished,
                        http_status=e.status_code,
                        external_publication_id=None,
                        error_code="publish_error",
                        error_detail=det,
                        result="failed",
                        audit_extra=li_audit,
                    )
                    post.status = PostStatus.PUBLISH_FAILED
                    SocialService._commit_manual_publish(db, campaign)
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail=(
                            f"LinkedIn API error ({e.status_code}): {str(e)[:800]}"
                            + (f" | {e.response_text[:6000]}" if e.response_text else "")
                        )[:8000],
                    ) from e
            elif account.platform == PlatformType.INSTAGRAM:
                ig_preflight = scheduled_publish_validate_media_for_platform(post, "instagram")
                if ig_preflight:
                    finished = datetime.now(timezone.utc)
                    ig_audit = instagram_publish_audit_context(post)
                    SocialService._record_manual_publish_attempt(
                        db,
                        tenant_id=tenant_id,
                        post=post,
                        account=account,
                        campaign=campaign,
                        attempt_no=attempt_no,
                        started=started,
                        finished=finished,
                        http_status=None,
                        external_publication_id=None,
                        error_code="instagram_media_preflight",
                        error_detail=ig_preflight[:8000],
                        result="failed",
                        audit_extra=ig_audit,
                    )
                    post.status = PostStatus.PUBLISH_FAILED
                    SocialService._commit_manual_publish(db, campaign)
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=ig_preflight,
                    )
                extra = post_extra_data_for_publish(post)
                ig_audit = instagram_publish_audit_context(post)
                publish_audit_extra = ig_audit
                image_url = instagram_require_graph_image_url(post)
                native_host = account_uses_instagram_native_graph(
                    account.extra_data if isinstance(account.extra_data, dict) else None
                )
                client = InstagramClient(
                    access,
                    account.account_id or "",
                    use_instagram_graph_host=native_host,
                )
                try:
                    result = client.post_content(
                        worker_compose_publish_caption(post),
                        image_url,
                        extra_data=extra if extra else None,
                    )
                except InstagramApiError as e:
                    finished = datetime.now(timezone.utc)
                    det = str(e)[:8000]
                    if e.response_text:
                        det = (str(e) + " | " + e.response_text)[:8000]
                    SocialService._record_manual_publish_attempt(
                        db,
                        tenant_id=tenant_id,
                        post=post,
                        account=account,
                        campaign=campaign,
                        attempt_no=attempt_no,
                        started=started,
                        finished=finished,
                        http_status=e.status_code,
                        external_publication_id=None,
                        error_code="publish_error",
                        error_detail=det,
                        result="failed",
                        audit_extra=ig_audit,
                    )
                    post.status = PostStatus.PUBLISH_FAILED
                    SocialService._commit_manual_publish(db, campaign)
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail=f"Instagram API error ({e.status_code or 'n/a'}): {str(e)[:400]}",
                    ) from e
            else:
                finished = datetime.now(timezone.utc)
                SocialService._record_manual_publish_attempt(
                    db,
                    tenant_id=tenant_id,
                    post=post,
                    account=account,
                    campaign=campaign,
                    attempt_no=attempt_no,
                    started=started,
                    finished=finished,
                    http_status=None,
                    external_publication_id=None,
                    error_code="unsupported_platform",
                    error_detail=str(account.platform),
                    result="failed",
                )
                post.status = PostStatus.PUBLISH_FAILED
                SocialService._commit_manual_publish(db, campaign)
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Unsupported platform: {account.platform}",
                )

            finished = datetime.now(timezone.utc)
            http_st = result.get("http_status") if isinstance(result.get("http_status"), int) else None
            SocialService._record_manual_publish_attempt(
                db,
                tenant_id=tenant_id,
                post=post,
                account=account,
                campaign=campaign,
                attempt_no=attempt_no,
                started=started,
                finished=finished,
                http_status=http_st,
                external_publication_id=result.get("post_id") if isinstance(result.get("post_id"), str) else None,
                error_code=None,
                error_detail=None,
                result="success",
                audit_extra=publish_audit_extra,
            )

            post.status = PostStatus.PUBLISHED
            post.published_post_id = result.get("post_id")
            post.published_at = datetime.now(timezone.utc)

            SocialService._commit_manual_publish(db, campaign)
            db.refresh(post)
            return post

        except HTTPException:
            raise
        except Exception as e:
            finished = datetime.now(timezone.utc)
            SocialService._record_manual_publish_attempt(
                db,
                tenant_id=tenant_id,
                post=post,
                account=account,
                campaign=campaign,
                attempt_no=attempt_no,
                started=started,
                finished=finished,
                http_status=None,
                external_publication_id=None,
                error_code="internal_error",
                error_detail=str(e)[:8000],
                result="failed",
            )
            post.status = PostStatus.PUBLISH_FAILED
            SocialService._commit_manual_publish(db, campaign)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to publish post: {str(e)}",
            ) from e
