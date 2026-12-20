"""HTTP-level tests for PUT /partner-configs/{partner_id}/billing (real router,
real service, mocked repository/user/partner collaborators)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.components.cache.helper import CacheHelper
from src.components.common.constants import CurrentUserMap
from src.components.partner.error import PartnerNotFoundError
from src.components.partner_config.controllers import PartnerConfigController
from src.components.partner_config.services import PartnerConfigService
from src.components.rbac.permission_dependency import PermissionDependency

PARTNER = UUID("11111111-1111-1111-1111-111111111111")
ADMIN = UUID("44444444-4444-4444-4444-444444444444")
URL = "/partner-configs/{}/billing".format(PARTNER)
BODY = {"voice_rate": "1.25", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"}


def _const(value):
    """A zero-parameter dependency returning ``value`` itself. (A ``lambda v=v: v`` would
    make FastAPI treat ``v`` as a query param and deep-copy the mock on every request.)"""

    def dependency():
        return value

    return dependency


class Rig:
    def __init__(self, monkeypatch):
        async def allow(self, request):  # RBAC itself is covered elsewhere
            return None

        monkeypatch.setattr(PermissionDependency, "__call__", allow)
        self.repo = AsyncMock()
        self.repo.upsert_config_value.return_value = SimpleNamespace(
            id=UUID("55555555-5555-5555-5555-555555555555"),
            key="obotaai_billing_config",
            value=BODY,
            partner_id=PARTNER,
            created_at=1,
            history=[],
        )
        logger = MagicMock()
        self.users = MagicMock(is_user_internal=AsyncMock(return_value=True))
        self.partners = MagicMock(get_partner_by_id=AsyncMock(return_value=object()))
        service = PartnerConfigService(self.repo, logger, AsyncMock(spec=CacheHelper))

        app = FastAPI()

        @app.middleware("http")
        async def set_user(request, call_next):
            request.state.user = {CurrentUserMap.USER_ID: ADMIN, CurrentUserMap.PARTNER_ID: PARTNER}
            return await call_next(request)

        app.include_router(PartnerConfigController.partner_config_router)

        # Override the route's declared dependencies directly (by parameter name).
        # Deliberately NOT using Container.wire(): wiring patches classes imported into
        # the controller module (e.g. PartnerConfigService) and leaks into other tests.
        route = next(
            r for r in PartnerConfigController.partner_config_router.routes
            if r.path == "/partner-configs/{partner_id}/billing" and "PUT" in r.methods
        )
        provided = {
            "console_service_logger": logger,
            "partner_config_service": service,
            "partner_service": self.partners,
            "user_svc": self.users,
        }
        overridden = set()
        for dep in route.dependant.dependencies:
            if dep.name in provided:
                value = provided[dep.name]
                app.dependency_overrides[dep.call] = _const(value)
                overridden.add(dep.name)
        assert overridden == set(provided), "route dependencies changed: {}".format(overridden)
        self.client = TestClient(app)

    def close(self):
        pass


@pytest.fixture
def rig(monkeypatch):
    r = Rig(monkeypatch)
    yield r
    r.close()


def test_internal_user_sets_config(rig):
    resp = rig.client.put(URL, json=BODY)
    assert resp.status_code == 200, resp.text
    rig.users.is_user_internal.assert_awaited()
    rig.partners.get_partner_by_id.assert_awaited_once_with(PARTNER)
    rig.repo.upsert_config_value.assert_awaited_once()
    args = rig.repo.upsert_config_value.await_args.args
    assert args[0] == PARTNER and args[1] == "obotaai_billing_config"
    assert args[2] == {"voice_rate": "1.25", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"}


def test_partner_admin_gets_401_and_nothing_is_written(rig):
    rig.users.is_user_internal.return_value = False
    resp = rig.client.put(URL, json=BODY)
    assert resp.status_code == 401
    rig.users.is_user_internal.assert_awaited()  # rejected by the internal-user check, not by accident
    rig.repo.upsert_config_value.assert_not_awaited()
    rig.partners.get_partner_by_id.assert_not_awaited()  # does not even reveal whether the partner exists


def test_unknown_partner_is_404_and_nothing_is_written(rig):
    rig.partners.get_partner_by_id.side_effect = PartnerNotFoundError(PARTNER)
    resp = rig.client.put(URL, json=BODY)
    assert resp.status_code == 404
    rig.partners.get_partner_by_id.assert_awaited_once()  # rejected by the partner lookup
    rig.repo.upsert_config_value.assert_not_awaited()


@pytest.mark.parametrize(
    "body",
    [
        {},
        {**BODY, "voice_rate": "-1"},
        {**BODY, "voice_billing_mode": "HOURLY"},
        {**BODY, "extra": "x"},
        {"voice_rate": "1", "voice_billing_mode": "MINUTE_BASED"},
    ],
)
def test_invalid_body_is_422_and_nothing_is_written(rig, body):
    resp = rig.client.put(URL, json=body)
    assert resp.status_code == 422
    rig.repo.upsert_config_value.assert_not_awaited()


def test_bad_partner_id_is_422(rig):
    assert rig.client.put("/partner-configs/not-a-uuid/billing", json=BODY).status_code == 422
