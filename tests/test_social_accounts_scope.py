"""Per-client social account listing and tenant validation (Milestone 4 / Checkpoint 3)."""

import uuid

import pytest
from fastapi import HTTPException

from app.modules.agencies.models import Agency
from app.modules.social.models import PlatformType, SocialAccount
from app.modules.social.service import SocialService
from app.modules.clients.models import Client
from app.modules.tenants.models import Tenant

from tests.helpers import make_tenant_agency_client_user


def _social_row(
    *,
    tenant_id: str,
    client_id: str | None,
    name: str = "Acc",
) -> SocialAccount:
    return SocialAccount(
        id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        client_id=client_id,
        platform=PlatformType.LINKEDIN,
        account_name=name,
        is_active=True,
    )


def test_get_accounts_filters_by_client_id(db):
    tenant, agency, client_a, _user = make_tenant_agency_client_user(db, email_prefix="socscope")
    client_b = Client(agency_id=agency.id, name="Other client", is_active=True)
    db.add(client_b)
    db.flush()

    a1 = _social_row(tenant_id=tenant.id, client_id=client_a.id, name="A1")
    b1 = _social_row(tenant_id=tenant.id, client_id=client_b.id, name="B1")
    pool = _social_row(tenant_id=tenant.id, client_id=None, name="Pool")
    db.add_all([a1, b1, pool])
    db.commit()

    rows = SocialService.get_accounts(db, tenant.id, client_id=client_a.id)
    assert len(rows) == 1
    assert rows[0].id == a1.id


def test_link_workspace_excludes_current_client_accounts(db):
    tenant, agency, client_a, _user = make_tenant_agency_client_user(db, email_prefix="socws")
    client_b = Client(agency_id=agency.id, name="Client B", is_active=True)
    db.add(client_b)
    db.flush()

    a1 = _social_row(tenant_id=tenant.id, client_id=client_a.id)
    b1 = _social_row(tenant_id=tenant.id, client_id=client_b.id)
    pool = _social_row(tenant_id=tenant.id, client_id=None)
    db.add_all([a1, b1, pool])
    db.commit()

    ws = SocialService.get_link_workspace_accounts(db, tenant.id, client_a.id)
    ids = {r.id for r in ws}
    assert a1.id not in ids
    assert b1.id in ids
    assert pool.id in ids


def test_assert_client_in_tenant_rejects_other_tenant_client(db):
    tenant_a, _agency_a, client_a, _ua = make_tenant_agency_client_user(db, email_prefix="ta")
    # Second hierarchy must use a different tenant — helpers reuse get_or_create_default_tenant().
    tenant_b = Tenant(name="Tenant B", slug=f"tb-{uuid.uuid4().hex[:12]}", is_active=True)
    db.add(tenant_b)
    db.flush()
    agency_b = Agency(
        tenant_id=tenant_b.id,
        name="Agency B",
        slug=f"tb-ag-{uuid.uuid4().hex[:10]}",
        is_active=True,
    )
    db.add(agency_b)
    db.flush()
    client_b = Client(agency_id=agency_b.id, name="Client other tenant", is_active=True)
    db.add(client_b)
    db.commit()

    SocialService.assert_client_in_tenant(db, client_a.id, tenant_a.id)

    with pytest.raises(HTTPException) as exc:
        SocialService.assert_client_in_tenant(db, client_b.id, tenant_a.id)
    assert exc.value.status_code == 404
