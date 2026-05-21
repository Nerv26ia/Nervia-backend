from fastapi import APIRouter, Depends, HTTPException, status, Query, Response
from sqlalchemy.orm import Session
from typing import List, Optional
from app.database import get_db
from app.modules.social.schemas import (
    SocialAccountCreate,
    SocialAccountResponse,
    SocialAccountUpdate,
    PostPublishRequest,
)
from app.modules.social.service import SocialService
from app.modules.campaigns.schemas import PostResponse
from app.modules.social.models import PlatformType
from app.dependencies import get_current_tenant
from app.modules.tenants.models import Tenant

router = APIRouter(prefix="/social", tags=["social"])


@router.post("/accounts", response_model=SocialAccountResponse, status_code=status.HTTP_201_CREATED)
def create_account(
    account_data: SocialAccountCreate,
    db: Session = Depends(get_db),
    current_tenant: Tenant = Depends(get_current_tenant),
):
    """Connect a social media account (requires client_id)."""
    return SocialService.create_account(db, account_data, current_tenant.id)


@router.get("/accounts", response_model=List[SocialAccountResponse])
def get_accounts(
    db: Session = Depends(get_db),
    current_tenant: Tenant = Depends(get_current_tenant),
    client_id: Optional[str] = Query(
        None,
        description="Return only social accounts linked to this client (must exist in your tenant).",
    ),
    link_workspace_for_client: Optional[str] = Query(
        None,
        description=(
            "Alternative to client_id: return tenant accounts that are unassigned or linked to a "
            "different client, for linking into the given client. The UUID must be a client in your tenant."
        ),
    ),
    platform: Optional[PlatformType] = Query(None),
):
    """
    Exactly one of `client_id` or `link_workspace_for_client` is required (Checkpoint 3 — client scoping).
    """
    tid = str(current_tenant.id)
    has_client = bool(client_id and client_id.strip())
    has_workspace = bool(link_workspace_for_client and link_workspace_for_client.strip())
    if has_client == has_workspace:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide exactly one of: client_id, or link_workspace_for_client",
        )
    if has_client:
        cid = client_id.strip()
        SocialService.assert_client_in_tenant(db, cid, tid)
        return SocialService.get_accounts(db, tid, platform=platform, client_id=cid)
    wid = link_workspace_for_client.strip()
    SocialService.assert_client_in_tenant(db, wid, tid)
    return SocialService.get_link_workspace_accounts(db, tid, wid, platform)


@router.get("/accounts/{account_id}", response_model=SocialAccountResponse)
def get_account(
    account_id: str,
    db: Session = Depends(get_db),
    current_tenant: Tenant = Depends(get_current_tenant),
):
    """Get one social account by id."""
    return SocialService.get_account_by_id(db, account_id, current_tenant.id)


@router.patch("/accounts/{account_id}", response_model=SocialAccountResponse)
def update_account(
    account_id: str,
    body: SocialAccountUpdate,
    db: Session = Depends(get_db),
    current_tenant: Tenant = Depends(get_current_tenant),
):
    """Update display name, external id, active flag, OAuth tokens, or reassign client."""
    return SocialService.update_account(db, account_id, current_tenant.id, body)


@router.delete("/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(
    account_id: str,
    db: Session = Depends(get_db),
    current_tenant: Tenant = Depends(get_current_tenant),
):
    """Remove a social account and related queue rows (legacy scheduled posts + publication tasks)."""
    SocialService.delete_account(db, account_id, current_tenant.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/publish", response_model=PostResponse)
def publish_post(
    request: PostPublishRequest,
    db: Session = Depends(get_db),
    current_tenant: Tenant = Depends(get_current_tenant),
):
    """Publish a post to social media (manual)."""
    return SocialService.publish_post(
        db, request.post_id, request.social_account_id, current_tenant.id
    )
