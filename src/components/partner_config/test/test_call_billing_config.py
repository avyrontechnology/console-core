"""Call billing config: who may set it, what is stored, and that the generic
partner-config paths can never write it."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from pydantic import ValidationError

from src.components.cache.helper import CacheHelper
from src.components.common.constants import CurrentUserMap
from src.components.partner_config.constants import PartnerConfigEnum
from src.components.partner_config.schemas import PartnerConfigData
from src.components.partner_config.services import PartnerConfigService
from src.components.wallet.billing import OBOTAAI_BILLING_CONFIG_KEY, CallBillingConfig
from src.exceptions import AuthException

PARTNER = UUID("11111111-1111-1111-1111-111111111111")
ADMIN = UUID("44444444-4444-4444-4444-444444444444")
CONFIG = CallBillingConfig.model_validate(
    {"voice_rate": "1.25", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"}
)


def saved_row():
    return SimpleNamespace(
        id=UUID("55555555-5555-5555-5555-555555555555"),
        key=OBOTAAI_BILLING_CONFIG_KEY,
        value=CONFIG.to_storage(),
        partner_id=PARTNER,
        created_at=1,
        history=[],
    )


@pytest.mark.asyncio
class TestSetCallBillingConfig:
    @pytest.fixture(autouse=True)
    def setup(self, mock_logger):
        self.repo = AsyncMock()
        self.repo.upsert_config_value.return_value = saved_row()
        self.cache = AsyncMock(spec=CacheHelper)
        self.service = PartnerConfigService(
            partner_config_repository=self.repo,
            console_service_logger=mock_logger,
            console_service_cache=self.cache,
        )
        self.user = {CurrentUserMap.USER_ID: ADMIN, CurrentUserMap.PARTNER_ID: PARTNER}

    async def test_internal_user_can_set_and_value_is_stored_exactly(self):
        users = MagicMock(is_user_internal=AsyncMock(return_value=True))
        result = await self.service.set_call_billing_config(PARTNER, CONFIG, self.user, users)
        self.repo.upsert_config_value.assert_awaited_once_with(
            PARTNER,
            OBOTAAI_BILLING_CONFIG_KEY,
            {"voice_rate": "1.25", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"},
            ADMIN,
        )
        assert result.key == OBOTAAI_BILLING_CONFIG_KEY
        self.cache.clear_pattern.assert_awaited()

    async def test_partner_admin_cannot_set_their_own_rate(self):
        """The partner being billed must never set the price it pays."""
        users = MagicMock(is_user_internal=AsyncMock(return_value=False))
        with pytest.raises(AuthException):
            await self.service.set_call_billing_config(PARTNER, CONFIG, self.user, users)
        self.repo.upsert_config_value.assert_not_awaited()
        self.cache.clear_pattern.assert_not_awaited()

    async def test_does_not_trigger_logout_or_notification_side_effects(self):
        # Only the repository upsert + cache clear happen; no session/notification calls exist on this path.
        users = MagicMock(is_user_internal=AsyncMock(return_value=True))
        await self.service.set_call_billing_config(PARTNER, CONFIG, self.user, users)
        assert [c[0] for c in self.repo.method_calls] == ["upsert_config_value"]


class TestGenericPathsCannotWriteBilling:
    def test_key_is_not_in_the_generic_key_enum(self):
        # POST /partner-config validates keys against this enum.
        assert OBOTAAI_BILLING_CONFIG_KEY not in {m.value for m in PartnerConfigEnum}

    def test_generic_patch_schema_has_no_billing_field_and_ignores_it(self):
        assert OBOTAAI_BILLING_CONFIG_KEY not in PartnerConfigData.model_fields
        data = PartnerConfigData.model_validate({OBOTAAI_BILLING_CONFIG_KEY: {"voice_rate": "0"}})
        assert OBOTAAI_BILLING_CONFIG_KEY not in data.model_dump(exclude_unset=True)


class TestRequestSchema:
    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"voice_rate": "1", "voice_billing_mode": "MINUTE_BASED"},
            {"voice_rate": "-5", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"},
            {"voice_rate": "1", "voice_billing_mode": "HOURLY", "currency": "INR"},
            {"voice_rate": "1", "voice_billing_mode": "MINUTE_BASED", "currency": "INR", "extra": 1},
        ],
    )
    def test_invalid_payload_is_rejected_before_anything_is_written(self, body):
        with pytest.raises(ValidationError):
            CallBillingConfig.model_validate(body)
