"""Shared factories for backend tests (tenant → agency → client → user → campaign)."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.modules.agencies.models import Agency
from app.modules.auth.schemas import UserCreate
from app.modules.auth.service import AuthService
from app.modules.campaigns.schemas import CampaignCreate
from app.modules.campaigns.service import CampaignService
from app.modules.clients.models import Client
from app.modules.tenants.service import TenantService


def make_tenant_agency_client_user(db: Session, email_prefix: str = "qa") -> tuple:
    """
    Build a consistent hierarchy: Tenant → Agency → Client, and a User on that tenant
    with agency_id set (matches production registration).
    """
    tenant = TenantService.get_or_create_default_tenant(db)
    slug = f"{email_prefix}-agency-{uuid.uuid4().hex[:10]}"
    agency = Agency(
        tenant_id=tenant.id,
        name="QA Test Agency",
        slug=slug,
        is_active=True,
    )
    db.add(agency)
    db.flush()

    client = Client(
        agency_id=agency.id,
        name="QA Test Client",
        is_active=True,
    )
    db.add(client)
    db.flush()

    user = AuthService.register_user(
        db,
        UserCreate(
            email=f"{email_prefix}_{uuid.uuid4().hex[:10]}@example.com",
            full_name="QA Test User",
            password="TestPass123",
        ),
        tenant.id,
    )
    user.agency_id = agency.id
    db.commit()
    db.refresh(user)
    db.refresh(client)
    db.refresh(agency)
    return tenant, agency, client, user


def create_campaign_for_tests(
    db: Session,
    *,
    agency_id: str,
    user_id: str,
    client_id: str,
    name: str = "Test Campaign",
    description: str = "Test Description",
    language: str = "es",
):
    data = CampaignCreate(
        name=name,
        description=description,
        language=language,
        client_id=client_id,
    )
    return CampaignService.create_campaign(db, data, agency_id, user_id)
