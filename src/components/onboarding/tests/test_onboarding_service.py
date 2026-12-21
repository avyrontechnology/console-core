import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from src.components.auth.schema import UserData
from src.components.onboarding.constants import (
    AgentFocus,
    EntryAction,
    OnboardingStatus,
    OnboardingStep,
)
from src.components.onboarding.schemas import (
    OnboardingCompleteRequest,
    OnboardingFocusRequest,
    OnboardingProfileRequest,
    OnboardingReferralRequest,
)
from src.components.onboarding.services import (
    OnboardingConflictError,
    OnboardingNotFoundError,
    OnboardingRateLimitError,
    OnboardingService,
    _otp_digest,
)
from src.exceptions import AuthException


class _FakeScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _FakeSession:
    def __init__(self, execute_values=None, get_map=None):
        self._execute_values = list(execute_values or [])
        self._get_map = dict(get_map or {})
        self.added = []
        self.committed = False
        self.rolled_back = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def execute(self, *args, **kwargs):
        val = self._execute_values.pop(0) if self._execute_values else None
        return _FakeScalarResult(val)

    async def get(self, model, key):
        return self._get_map.get((model, key))

    def add(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = uuid4()
        self.added.append(obj)

    def add_all(self, objs):
        for obj in objs:
            self.add(obj)

    async def flush(self):
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid4()

    async def commit(self):
        self.committed = True

    async def rollback(self):
        self.rolled_back = True

    async def refresh(self, obj):
        return obj


def _make_service(session_factory, cache=None):
    cache = cache or AsyncMock()
    auth_utility = AsyncMock()
    auth_utility.get_password_hash = AsyncMock(return_value="hashed-pw")
    auth_utility.create_access_token = AsyncMock(return_value="jwt-token")
    user_session_service = AsyncMock()
    user_session_service.create_user_session = AsyncMock(
        return_value=SimpleNamespace(is_active=True)
    )
    location_service = AsyncMock()
    wallet_service = AsyncMock()
    logger = MagicMock()
    return OnboardingService(
        session_factory=session_factory,
        cache_helper=cache,
        auth_utility=auth_utility,
        user_session_service=user_session_service,
        location_service=location_service,
        wallet_service=wallet_service,
        logger=logger,
    ), {
        "cache": cache,
        "auth_utility": auth_utility,
        "location_service": location_service,
        "wallet_service": wallet_service,
    }


def _valid_signup_data(**overrides):
    base = dict(
        name="Sam Altman",
        email="sam@acme.com",
        workspace_name="Acme Corp",
        password="StrongPassword!1",
    )
    base.update(overrides)
    return UserData(**base)


@pytest.mark.asyncio
async def test_start_signup_requires_workspace_name():
    service, _ = _make_service(lambda: _FakeSession())
    with pytest.raises(ValueError, match="Workspace name is required"):
        await service.start_signup(_valid_signup_data(workspace_name=None))


@pytest.mark.asyncio
async def test_start_signup_stores_pending_in_redis_without_db_writes():
    sessions = []

    def sf():
        s = _FakeSession(execute_values=[None, None])
        sessions.append(s)
        return s

    service, deps = _make_service(sf)
    with patch(
        "src.components.onboarding.services.send_onboarding_otp_email",
        new_callable=AsyncMock,
    ) as send_mock:
        result = await service.start_signup(_valid_signup_data())

    assert result["email"] == "sam@acme.com"
    assert result["workspace_name"] == "Acme Corp"
    assert result["current_step"] == OnboardingStep.VERIFY_EMAIL.value
    # No DB row added before OTP verification
    assert all(len(s.added) == 0 for s in sessions)
    deps["cache"].set_cache.assert_awaited_once()
    saved = deps["cache"].set_cache.call_args.kwargs["value"]
    assert saved["hashed_password"] == "hashed-pw"
    assert "password" not in saved
    assert saved["workspace_name"] == "Acme Corp"
    send_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_start_signup_rejects_duplicate_workspace_name():
    service, _ = _make_service(lambda: _FakeSession(execute_values=[None, uuid4()]))
    with pytest.raises(OnboardingConflictError, match="workspace with this name"):
        await service.start_signup(_valid_signup_data())


@pytest.mark.asyncio
async def test_verify_email_provisions_exact_workspace_and_admin_role():
    role = SimpleNamespace(id=uuid4(), hierarchy=1)
    created_sessions = []

    def sf():
        # First call: _check_signup_conflicts (email, workspace); second: transaction (role)
        idx = len(created_sessions)
        if idx == 0:
            s = _FakeSession(execute_values=[None, None])
        else:
            s = _FakeSession(execute_values=[role])
        created_sessions.append(s)
        return s

    pending = {
        "name": "Sam Altman",
        "email": "sam@acme.com",
        "workspace_name": "Exact Workspace LLC",
        "hashed_password": "hashed-pw",
        "designation": None,
        "phone_number": None,
        "alternate_phone_number": None,
        "country_id": None,
        "state_id": None,
        "city_id": None,
        "cloud_agent_number": None,
        "otp_digest": _otp_digest("sam@acme.com", "123456"),
        "attempts": 0,
        "resend_count": 0,
        "last_sent_at": int(time.time()),
        "expires_at": int(time.time()) + 600,
    }
    cache = AsyncMock()
    cache.get_cache = AsyncMock(return_value=pending)
    service, deps = _make_service(sf, cache=cache)

    fake_request = SimpleNamespace(
        headers={"User-Agent": "pytest"},
        client=SimpleNamespace(host="127.0.0.1"),
    )
    result = await service.verify_email_and_provision(
        fake_request, "sam@acme.com", "123456"
    )

    assert result["access_token"] == "jwt-token"
    assert result["partner"]["name"] == "Exact Workspace LLC"
    assert result["onboarding"]["current_step"] == OnboardingStep.PROFILE.value

    tx = created_sessions[1]
    assert tx.committed is True
    partners = [o for o in tx.added if o.__class__.__name__ == "Partner"]
    users = [o for o in tx.added if o.__class__.__name__ == "User"]
    assert len(partners) == 1
    assert partners[0].name == "Exact Workspace LLC"
    assert partners[0].company_legal_name == "Exact Workspace LLC"
    assert len(users) == 1
    assert users[0].role_id == role.id
    assert users[0].parent_id is None
    assert users[0].is_admin is True
    assert users[0].is_email_verified is True
    deps["wallet_service"].create_wallet.assert_awaited_once_with(partners[0].id)
    cache.delete_cache.assert_awaited_once()


@pytest.mark.asyncio
async def test_verify_email_wrong_otp_increments_attempts():
    pending = {
        "email": "sam@acme.com",
        "workspace_name": "Acme",
        "otp_digest": _otp_digest("sam@acme.com", "123456"),
        "attempts": 0,
        "expires_at": int(time.time()) + 600,
    }
    cache = AsyncMock()
    cache.get_cache = AsyncMock(return_value=pending)
    service, _ = _make_service(lambda: _FakeSession(), cache=cache)

    with pytest.raises(AuthException, match="Invalid verification code"):
        await service.verify_email_and_provision(
            SimpleNamespace(headers={}, client=None), "sam@acme.com", "000000"
        )
    assert cache.set_cache.call_args.kwargs["value"]["attempts"] == 1


@pytest.mark.asyncio
async def test_resend_otp_respects_cooldown():
    pending = {
        "email": "sam@acme.com",
        "workspace_name": "Acme",
        "last_sent_at": int(time.time()),
        "resend_count": 0,
    }
    cache = AsyncMock()
    cache.get_cache = AsyncMock(return_value=pending)
    service, _ = _make_service(lambda: _FakeSession(), cache=cache)

    with pytest.raises(OnboardingRateLimitError, match="Please wait"):
        await service.resend_otp("sam@acme.com")


@pytest.mark.asyncio
async def test_verify_email_missing_pending_raises_not_found():
    cache = AsyncMock()
    cache.get_cache = AsyncMock(return_value=None)
    service, _ = _make_service(lambda: _FakeSession(), cache=cache)

    with pytest.raises(OnboardingNotFoundError):
        await service.verify_email_and_provision(
            SimpleNamespace(headers={}, client=None), "nobody@acme.com", "123456"
        )


def test_user_data_allows_optional_phone_and_empty_strings():
    u = _valid_signup_data(
        phone_number="",
        alternate_phone_number="  ",
        designation="",
        cloud_agent_number="",
    )
    assert u.phone_number is None
    assert u.alternate_phone_number is None
    assert u.designation is None
    assert u.cloud_agent_number is None
    assert u.partner_id is None


@pytest.mark.asyncio
async def test_profile_focus_referral_status_complete_transitions():
    uid = uuid4()
    pid = uuid4()
    from src.components.partner.models import Partner
    from src.components.user.models import User

    fake_user = SimpleNamespace(
        id=uid,
        name="Sam Altman",
        email="sam@acme.com",
        partner_id=pid,
        designation=None,
        phone_number=None,
        alternate_phone_number=None,
        country_id=None,
        state_id=None,
        city_id=None,
        cloud_agent_number=None,
        is_internal=False,
        is_email_verified=True,
        is_walkthrough_completed=False,
    )
    fake_partner = SimpleNamespace(id=pid, name="Acme Corp")
    fake_meta = SimpleNamespace(
        user_id=uid,
        meta_value=json.dumps({"current_step": OnboardingStep.PROFILE.value, "status": OnboardingStatus.IN_PROGRESS.value}),
    )

    def sf():
        return _FakeSession(
            execute_values=[fake_meta],
            get_map={(User, uid): fake_user, (Partner, pid): fake_partner},
        )

    service, _ = _make_service(sf)

    prof = await service.save_profile(
        uid, OnboardingProfileRequest(designation="CTO", phone_number="+919876543210")
    )
    assert prof["current_step"] == OnboardingStep.FOCUS.value
    assert fake_user.designation == "CTO"
    assert fake_user.phone_number == "+919876543210"

    foc = await service.save_focus(
        uid, OnboardingFocusRequest(agent_focus=AgentFocus.SALES)
    )
    assert foc["current_step"] == OnboardingStep.REFERRAL.value

    ref = await service.save_referral(uid, OnboardingReferralRequest(skip=True))
    assert ref["current_step"] == OnboardingStep.PROVISIONING.value

    st = await service.get_status(uid)
    assert st["current_step"] == OnboardingStep.READY.value
    assert st["status"] == OnboardingStatus.READY.value
    assert all(s["status"] == "completed" for s in st["provisioning_steps"])

    comp = await service.complete(
        SimpleNamespace(headers={}, client=None),
        uid,
        OnboardingCompleteRequest(entry_action=EntryAction.SKIP_TO_DASHBOARD),
    )
    assert comp["current_step"] == OnboardingStep.COMPLETED.value
    assert comp["redirect_to"] == "/"
    assert comp["access_token"] == "jwt-token"
