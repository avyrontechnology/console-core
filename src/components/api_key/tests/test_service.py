from uuid import UUID
import pytest
from unittest.mock import AsyncMock, MagicMock
from src.components.api_key.services import ApiKeyService
from src.components.api_key.schemas import ApiKeyResponse
from src.components.api_key.errors import ApiKeyNotFoundError
from src.components.api_key.constants import ApiKeyResponseMessage
from src.exceptions import ApiKeyException
from src.components.common.constants import CurrentUserMap
from src.loggers.console_service_logger import ConsoleServiceLogger
from src.components.partner.error import PartnerNotFoundError
from src.components.cache import Keys as RedisKeys
from src.components.cache import TTL as RedisTTL


@pytest.mark.asyncio
class TestApiKeyService:

    @pytest.fixture(autouse=True)
    def setup(self):
        self.api_key_repository_mock = AsyncMock()
        self.logger_mock = AsyncMock(spec=ConsoleServiceLogger)
        self.cache_helper_mock = AsyncMock()
        self.auth_service_mock = AsyncMock()
        # Permission catalog used by scope validation.
        self.auth_service_mock.get_all_permission.return_value = [
            MagicMock(slug="talko:get_leads"),
            MagicMock(slug="talko:list_leads"),
        ]
        self.user_repository_mock = AsyncMock()
        # get_user_by_user_id succeeds (valid user) unless a test overrides it.
        self.user_repository_mock.get_user_by_user_id.return_value = MagicMock(id= UUID("11111111-1111-1111-1111-111111111111"))
        self.api_key_service = ApiKeyService(
            api_key_repository=self.api_key_repository_mock,
            console_service_logger=self.logger_mock,
            cache_helper=self.cache_helper_mock,
            auth_service=self.auth_service_mock,
            user_repository=self.user_repository_mock,
        )

        self.current_user = {
            CurrentUserMap.USER_ID: UUID("11111111-1111-1111-1111-111111111111"),
            CurrentUserMap.PARTNER_ID: UUID("10101010-1010-1010-1010-101010101010"),
            "name": "Api Key User",
        }

        self.api_key_response = ApiKeyResponse(
            id= UUID("11111111-1111-1111-1111-111111111111"),
            key="abcd1234efgh5678ijkl9012mnop3456qrst7890uvwx1234yzab5678cdef9012",
            description="Partner API key",
            scopes=["talko:get_leads"],
            user_context={"user_id": 1},
            is_active=True,
            partner_id= UUID("10101010-1010-1010-1010-101010101010"),
        )
        self.cache_helper_mock.get_cache.return_value = None

    # -------------------- generate_api_key --------------------

    async def test_generate_api_key_success(self):
        self.api_key_repository_mock.generate_api_key.return_value = self.api_key_response

        result = await self.api_key_service.generate_api_key(self.current_user)

        assert isinstance(result, ApiKeyResponse)
        assert result.partner_id== UUID("10101010-1010-1010-1010-101010101010")
        self.logger_mock.info.assert_called_with("Attempting to generate api key for partner: 10101010-1010-1010-1010-101010101010")

    async def test_generate_api_key_exception(self):
        self.api_key_repository_mock.generate_api_key.side_effect = Exception("DB error")

        with pytest.raises(Exception, match=r".*DB error.*"):
            await self.api_key_service.generate_api_key(self.current_user)

        self.logger_mock.error.assert_called_with("Unexpected error fetching countries.DB error")

    # -------------------- validate_api_key --------------------

    async def test_validate_api_key_success(self):
        self.api_key_repository_mock.validate_api_key.return_value = self.api_key_response

        result = await self.api_key_service.validate_api_key("abcd1234")

        assert isinstance(result, ApiKeyResponse)
        self.logger_mock.info.assert_any_call("Attempting to validate API key: abcd1234...")
        self.logger_mock.info.assert_any_call("API key validated successfully for partner_id: 10101010-1010-1010-1010-101010101010")

    async def test_validate_api_key_invalid(self):
        self.api_key_repository_mock.validate_api_key.return_value = None

        result = await self.api_key_service.validate_api_key("invalidkey")

        assert result is None
        self.logger_mock.warning.assert_called_with("Invalid or inactive API key: invalidkey...")

    async def test_validate_api_key_exception(self):
        self.api_key_repository_mock.validate_api_key.side_effect = Exception("DB error")

        with pytest.raises(Exception, match=r".*DB error.*"):
            await self.api_key_service.validate_api_key("abcd1234")

        self.logger_mock.error.assert_called_with(
            "Unexpected error validating API key abcd1234...: DB error"
        )

    # -------------------- get_api_key --------------------

    async def test_get_api_key_success(self):
        self.api_key_repository_mock.get_active_api_key.return_value = self.api_key_response
        current_user = {CurrentUserMap.USER_ID: UUID("12121212-1212-1212-1212-121212121212"), CurrentUserMap.PARTNER_ID: UUID("10101010-1010-1010-1010-101010101010")}
        auth_service = AsyncMock()
        result = await self.api_key_service.get_api_key(current_user=current_user,partner_id= UUID("10101010-1010-1010-1010-101010101010"), auth_service=auth_service)

        assert isinstance(result, ApiKeyResponse)
        assert result.scopes == ["talko:get_leads"]
        self.cache_helper_mock.get_cache.assert_awaited_once_with(
            key=RedisKeys.PARTNER_API_KEY.format(UUID("10101010-1010-1010-1010-101010101010"))
        )
        self.api_key_repository_mock.get_active_api_key.assert_awaited_once_with(UUID("10101010-1010-1010-1010-101010101010"))
        self.cache_helper_mock.set_cache.assert_awaited_once_with(
            key=RedisKeys.PARTNER_API_KEY.format(UUID("10101010-1010-1010-1010-101010101010")),
            value=self.api_key_response.dict(),
            ttl=RedisTTL.ONE_WEEK,
        )
        self.logger_mock.info.assert_any_call("Fetching active API key for partner_id: 10101010-1010-1010-1010-101010101010")

    async def test_get_api_key_success_by_super_admin(self):
        self.api_key_repository_mock.get_active_api_key.return_value = self.api_key_response
        current_user = {CurrentUserMap.USER_ID: UUID("12121212-1212-1212-1212-121212121212"), CurrentUserMap.PARTNER_ID: UUID("20020020-2002-2002-2002-200200200200")}
        auth_service = AsyncMock()
        auth_service.get_role_by_user_id.return_value = {"hierarchy": 0}
        result = await self.api_key_service.get_api_key(current_user=current_user,partner_id= UUID("10101010-1010-1010-1010-101010101010"), auth_service=auth_service)

        assert isinstance(result, ApiKeyResponse)
        auth_service.get_role_by_user_id.assert_awaited_once_with(UUID("12121212-1212-1212-1212-121212121212"))
      
    async def test_get_api_key_success_from_cache(self):
        self.cache_helper_mock.get_cache.return_value = self.api_key_response.dict()
        current_user = {CurrentUserMap.USER_ID: UUID("12121212-1212-1212-1212-121212121212"), CurrentUserMap.PARTNER_ID: UUID("10101010-1010-1010-1010-101010101010")}
        auth_service = AsyncMock()

        result = await self.api_key_service.get_api_key(
            current_user=current_user,
            partner_id= UUID("10101010-1010-1010-1010-101010101010"),
            auth_service=auth_service,
        )

        assert isinstance(result, ApiKeyResponse)
        assert result == self.api_key_response
        self.cache_helper_mock.get_cache.assert_awaited_once_with(
            key=RedisKeys.PARTNER_API_KEY.format(UUID("10101010-1010-1010-1010-101010101010"))
        )
        self.api_key_repository_mock.get_active_api_key.assert_not_awaited()
        self.cache_helper_mock.set_cache.assert_not_awaited()

    async def test_get_api_key_not_found(self):
        self.api_key_repository_mock.get_active_api_key.return_value = None
        current_user = {CurrentUserMap.USER_ID: UUID("12121212-1212-1212-1212-121212121212"), CurrentUserMap.PARTNER_ID: UUID("10101010-1010-1010-1010-101010101010")}
        auth_service = AsyncMock()
        with pytest.raises(ApiKeyNotFoundError):
            await self.api_key_service.get_api_key(current_user=current_user, partner_id= UUID("10101010-1010-1010-1010-101010101010"), auth_service=auth_service)

        self.logger_mock.warning.assert_called_with("No active API key found for partner_id: 10101010-1010-1010-1010-101010101010")

    async def test_get_api_key_exception(self):
        self.api_key_repository_mock.get_active_api_key.side_effect = Exception("DB error")
        current_user = {CurrentUserMap.USER_ID: UUID("12121212-1212-1212-1212-121212121212"), CurrentUserMap.PARTNER_ID: UUID("10101010-1010-1010-1010-101010101010")}
        auth_service = AsyncMock()
        with pytest.raises(Exception, match=r".*DB error.*"):
            await self.api_key_service.get_api_key(current_user=current_user, partner_id= UUID("10101010-1010-1010-1010-101010101010"), auth_service=auth_service)

        self.cache_helper_mock.get_cache.assert_awaited_once_with(
            key=RedisKeys.PARTNER_API_KEY.format(UUID("10101010-1010-1010-1010-101010101010"))
        )
        self.api_key_repository_mock.get_active_api_key.assert_awaited_once_with(UUID("10101010-1010-1010-1010-101010101010"))
        self.logger_mock.error.assert_called_with(
            "Unexpected error fetching API key for partner_id=10101010-1010-1010-1010-101010101010: DB error"
        )

    async def test_get_api_key_partner_not_found(self):
        self.api_key_repository_mock.get_active_api_key.side_effect = Exception("DB error")
        current_user = {CurrentUserMap.USER_ID: UUID("12121212-1212-1212-1212-121212121212"), CurrentUserMap.PARTNER_ID: UUID("10010010-1001-1001-1001-100100100100")}
        auth_service = AsyncMock()
        auth_service.get_role_by_user_id.return_value = {"hierarchy": 1}
        with pytest.raises(PartnerNotFoundError, match=r".*Partner not found, id: 10101010-1010-1010-1010-101010101010*"):
            await self.api_key_service.get_api_key(current_user=current_user, partner_id= UUID("10101010-1010-1010-1010-101010101010"), auth_service=auth_service)


    # -------------------- re_generate_api_key --------------------

    async def test_re_generate_api_key_success(self):
        self.api_key_repository_mock.inactivate_api_key.return_value = True
        self.api_key_repository_mock.generate_api_key.return_value = self.api_key_response

        result = await self.api_key_service.re_generate_api_key(self.current_user)

        assert isinstance(result, ApiKeyResponse)
        

    async def test_re_generate_api_key_exception(self):
        self.api_key_repository_mock.generate_api_key.side_effect = Exception("DB error")

        with pytest.raises(Exception, match=r".*DB error.*"):
            await self.api_key_service.re_generate_api_key(self.current_user)

        self.logger_mock.error.assert_called_with(
            "Unexpected error generating API key for partner: 10101010-1010-1010-1010-101010101010, Error: DB error"
        )

    # -------------------- inactivate_api_key --------------------

    async def test_inactivate_api_key_success(self):
        self.api_key_repository_mock.inactivate_api_key.return_value = True

        result = await self.api_key_service.inactivate_api_key(UUID("10101010-1010-1010-1010-101010101010"), self.current_user)

        assert result == ApiKeyResponseMessage.API_KEY_IN_ACTIVIATED
        self.logger_mock.info.assert_any_call(
            "Attempting to inactivate API key for partner_id=10101010-1010-1010-1010-101010101010 by user_id=11111111-1111-1111-1111-111111111111"
        )
        self.logger_mock.info.assert_any_call(
            "API key successfully inactivated for partner_id: 10101010-1010-1010-1010-101010101010 by user_id: 11111111-1111-1111-1111-111111111111"
        )

    async def test_inactivate_api_key_not_found(self):
        self.api_key_repository_mock.inactivate_api_key.return_value = None

        with pytest.raises(ApiKeyNotFoundError):
            await self.api_key_service.inactivate_api_key(UUID("10101010-1010-1010-1010-101010101010"), self.current_user)

        self.logger_mock.warning.assert_called_with(
            "No active API key found or already inactive for partner_id=10101010-1010-1010-1010-101010101010"
        )

    async def test_inactivate_api_key_exception(self):
        self.api_key_repository_mock.inactivate_api_key.side_effect = Exception("DB error")

        with pytest.raises(Exception, match=r".*DB error.*"):
            await self.api_key_service.inactivate_api_key(10, self.current_user)

        self.logger_mock.error.assert_called_with(
            "Unexpected error validating API key 10...: DB error"
        )

    # -------------------- scopes + user_context --------------------

    async def test_re_generate_api_key_with_valid_scopes(self):
        self.api_key_repository_mock.inactivate_api_key.return_value = True
        self.api_key_repository_mock.generate_api_key.return_value = self.api_key_response

        await self.api_key_service.re_generate_api_key(
            self.current_user, scopes=["talko:get_leads", "talko:list_leads"]
        )

        # scopes validated against the catalog, and user_context auto-derived
        # from the generating user (strictly {"user_id": <int>}).
        self.auth_service_mock.get_all_permission.assert_awaited_once()
        _, kwargs = self.api_key_repository_mock.generate_api_key.call_args
        assert kwargs["scopes"] == ["talko:get_leads", "talko:list_leads"]
        assert kwargs["user_context"] == {"user_id": "11111111-1111-1111-1111-111111111111"}

    async def test_re_generate_api_key_rejects_unknown_scope(self):
        with pytest.raises(ApiKeyException, match=r".*talko:bogus.*"):
            await self.api_key_service.re_generate_api_key(
                self.current_user, scopes=["talko:get_leads", "talko:bogus"]
            )
        self.api_key_repository_mock.generate_api_key.assert_not_awaited()

    async def test_update_api_key_metadata_success(self):
        self.api_key_repository_mock.update_active_api_key_metadata.return_value = (
            self.api_key_response
        )

        result = await self.api_key_service.update_api_key_metadata(
            current_user=self.current_user,
            partner_id= UUID("10101010-1010-1010-1010-101010101010"),
            scopes=["talko:list_leads"],
            user_context={"user_id": UUID("11111111-1111-1111-1111-111111111111")},
        )

        assert isinstance(result, ApiKeyResponse)
        self.api_key_repository_mock.update_active_api_key_metadata.assert_awaited_once_with(
            partner_id= UUID("10101010-1010-1010-1010-101010101010"),
            current_user_id= UUID("11111111-1111-1111-1111-111111111111"),
            scopes=["talko:list_leads"],
            user_context={"user_id": "11111111-1111-1111-1111-111111111111"},
            expires_at=None,
        )
        self.cache_helper_mock.delete_cache.assert_awaited_once_with(
            key=RedisKeys.PARTNER_API_KEY.format(UUID("10101010-1010-1010-1010-101010101010"))
        )

    async def test_update_api_key_metadata_no_active_key(self):
        self.api_key_repository_mock.update_active_api_key_metadata.return_value = None

        with pytest.raises(ApiKeyNotFoundError):
            await self.api_key_service.update_api_key_metadata(
                current_user=self.current_user,
                partner_id= UUID("10101010-1010-1010-1010-101010101010"),
                scopes=["talko:list_leads"],
            )

    # -------------------- user_context validation --------------------

    async def test_user_context_rejects_extra_keys(self):
        with pytest.raises(ApiKeyException, match=r".*name.*"):
            await self.api_key_service.re_generate_api_key(
                self.current_user, user_context={"user_id": 1, "name": "x"}
            )
        self.api_key_repository_mock.generate_api_key.assert_not_awaited()

    async def test_user_context_rejects_non_int_user_id(self):
        with pytest.raises(ApiKeyException, match=r".*must be a valid UUID.*"):
            await self.api_key_service.re_generate_api_key(
                self.current_user, user_context={"user_id": "5"}
            )

    async def test_user_context_rejects_unknown_user(self):
        from src.components.user.errors import UserNotFoundError

        self.user_repository_mock.get_user_by_user_id.side_effect = UserNotFoundError(UUID("99999999-9999-9999-9999-999999999999"))
        with pytest.raises(ApiKeyException, match=r".*not a valid user.*"):
            await self.api_key_service.re_generate_api_key(
                self.current_user, user_context={"user_id": UUID("99999999-9999-9999-9999-999999999999")}
            )

    async def test_user_context_accepts_valid_user_id(self):
        self.api_key_repository_mock.inactivate_api_key.return_value = True
        self.api_key_repository_mock.generate_api_key.return_value = self.api_key_response

        await self.api_key_service.re_generate_api_key(
            self.current_user, user_context={"user_id": UUID("11111111-1111-1111-1111-111111111111")}
        )

        self.user_repository_mock.get_user_by_user_id.assert_awaited_once_with(UUID("11111111-1111-1111-1111-111111111111"), UUID("10101010-1010-1010-1010-101010101010"))
        _, kwargs = self.api_key_repository_mock.generate_api_key.call_args
        assert kwargs["user_context"] == {"user_id": "11111111-1111-1111-1111-111111111111"}

    # -------------------- create_api_key (multi-key) --------------------

    async def test_create_api_key_success(self):
        self.api_key_repository_mock.generate_api_key.return_value = self.api_key_response

        result = await self.api_key_service.create_api_key(
            self.current_user, description="Obotaai integration"
        )

        assert isinstance(result, ApiKeyResponse)
        _, kwargs = self.api_key_repository_mock.generate_api_key.call_args
        assert kwargs["description"] == "Obotaai integration"
        # Does not touch any existing key — no inactivate call, unlike
        # re_generate_api_key.
        self.api_key_repository_mock.inactivate_api_key.assert_not_awaited()

    async def test_create_api_key_validates_scopes(self):
        with pytest.raises(ApiKeyException):
            await self.api_key_service.create_api_key(
                self.current_user, scopes=["not:a:real:slug"]
            )
        self.api_key_repository_mock.generate_api_key.assert_not_awaited()

    # -------------------- list_api_keys (multi-key) --------------------

    async def test_list_api_keys_success(self):
        other = ApiKeyResponse(
            id=UUID("22222222-2222-2222-2222-222222222222"),
            key="other-key-value",
            description="Second key",
            is_active=True,
            partner_id=UUID("10101010-1010-1010-1010-101010101010"),
        )
        self.api_key_repository_mock.list_api_keys_by_partner.return_value = [
            self.api_key_response,
            other,
        ]

        result = await self.api_key_service.list_api_keys(self.current_user)

        assert len(result) == 2
        assert all(isinstance(r, ApiKeyResponse) for r in result)
        self.api_key_repository_mock.list_api_keys_by_partner.assert_awaited_once_with(
            UUID("10101010-1010-1010-1010-101010101010")
        )

    # -------------------- revoke_api_key (multi-key) --------------------

    async def test_revoke_api_key_success(self):
        self.api_key_repository_mock.revoke_api_key_by_id.return_value = self.api_key_response

        result = await self.api_key_service.revoke_api_key(
            key_id=UUID("11111111-1111-1111-1111-111111111111"),
            current_user=self.current_user,
        )

        assert isinstance(result, ApiKeyResponse)
        self.api_key_repository_mock.revoke_api_key_by_id.assert_awaited_once_with(
            partner_id=UUID("10101010-1010-1010-1010-101010101010"),
            key_id=UUID("11111111-1111-1111-1111-111111111111"),
            current_user_id=UUID("11111111-1111-1111-1111-111111111111"),
        )
        self.cache_helper_mock.delete_cache.assert_awaited_once_with(
            key=RedisKeys.PARTNER_API_KEY.format(UUID("10101010-1010-1010-1010-101010101010"))
        )

    async def test_revoke_api_key_not_found(self):
        self.api_key_repository_mock.revoke_api_key_by_id.return_value = None

        with pytest.raises(ApiKeyNotFoundError):
            await self.api_key_service.revoke_api_key(
                key_id=UUID("99999999-9999-9999-9999-999999999999"),
                current_user=self.current_user,
            )


@pytest.mark.asyncio
async def test_create_with_audiences_issues_hash_only_key_and_returns_raw_once():
    from uuid import uuid4
    from unittest.mock import AsyncMock, MagicMock
    from src.components.api_key.hashing import hash_api_key, is_stored_placeholder
    from src.components.api_key.models import ApiKey
    from src.components.api_key.services import ApiKeyService
    from src.components.common.constants import CurrentUserMap

    partner_id, user_id = uuid4(), uuid4()
    saved = {}

    async def fake_generate(**kw):
        saved.update(kw)
        return ApiKey(id=uuid4(), partner_id=kw["partner_id"], is_active=True, key=kw["stored_key"],
                      key_hash=kw["key_hash"], key_prefix=kw["key_prefix"], audiences=kw["audiences"])

    repo = MagicMock(); repo.generate_api_key = AsyncMock(side_effect=fake_generate)
    svc = ApiKeyService(repo, MagicMock(), MagicMock(), auth_service=MagicMock(), user_repository=MagicMock())
    svc._ApiKeyService__resolve_partner_access = AsyncMock(return_value=(partner_id, user_id))
    out = await svc.create_api_key(current_user={CurrentUserMap.USER_ID: user_id, CurrentUserMap.PARTNER_ID: partner_id},
                                   audiences=["talko"])
    assert out.key.startswith("ck_live_")
    assert hash_api_key(out.key) == saved["key_hash"]
    assert is_stored_placeholder(saved["stored_key"]) and out.key not in saved["stored_key"]
    assert out.audiences == ["talko"]


@pytest.mark.asyncio
class TestMirrorEngineKey:
    def _svc(self):
        from unittest.mock import AsyncMock, MagicMock
        from src.components.api_key.services import ApiKeyService
        repo = MagicMock()
        repo.upsert_engine_mirror = AsyncMock()
        repo.revoke_engine_mirror = AsyncMock(return_value=True)
        return ApiKeyService(repo, MagicMock(), MagicMock()), repo

    async def test_upsert_and_revoke_delegate(self):
        from uuid import uuid4
        svc, repo = self._svc()
        assert await svc.mirror_engine_key("upsert", "k1", partner_id=uuid4(), name="n") is True
        repo.upsert_engine_mirror.assert_awaited_once()
        assert await svc.mirror_engine_key("revoke", "k1") is True
        repo.revoke_engine_mirror.assert_awaited_once_with("k1")

    @pytest.mark.parametrize("kw", [
        {"action": "upsert", "external_id": ""},
        {"action": "upsert", "external_id": "k1"},       # no partner
        {"action": "delete", "external_id": "k1"},       # unknown action
    ])
    async def test_bad_requests_are_rejected(self, kw):
        from src.exceptions import ApiKeyException
        svc, _ = self._svc()
        with pytest.raises(ApiKeyException):
            await svc.mirror_engine_key(**kw)


@pytest.mark.asyncio
class TestServiceKeys:
    PID = UUID("22222222-2222-2222-2222-222222222222")

    @pytest.fixture(autouse=True)
    def setup(self, monkeypatch):
        from src.config import settings as cfg  # noqa
        monkeypatch.setattr(cfg, "service_key_issuer_secret", "s3cret")
        self.repo = AsyncMock()
        self.svc = ApiKeyService(
            api_key_repository=self.repo, console_service_logger=AsyncMock(spec=ConsoleServiceLogger),
            cache_helper=AsyncMock(), auth_service=AsyncMock(), user_repository=AsyncMock(),
        )

    async def test_wrong_or_missing_secret_is_refused(self, monkeypatch):
        for bad in ("", "nope"):
            with pytest.raises(ApiKeyException):
                await self.svc.issue_service_key(issuer_secret=bad, partner_id=self.PID, description=None,
                                                 scopes=["talko:x"], audiences=["talko"], expires_at=None)
        from src.config import settings as cfg  # noqa
        monkeypatch.setattr(cfg, "service_key_issuer_secret", "")
        with pytest.raises(ApiKeyException):
            await self.svc.issue_service_key(issuer_secret="", partner_id=self.PID, description=None,
                                             scopes=["talko:x"], audiences=["talko"], expires_at=None)
        self.repo.generate_api_key.assert_not_called()

    async def test_unrestricted_key_is_refused(self):
        with pytest.raises(ApiKeyException):
            await self.svc.issue_service_key(issuer_secret="s3cret", partner_id=self.PID, description=None,
                                             scopes=[], audiences=["talko"], expires_at=None)

    async def test_issue_returns_raw_once_and_stores_hash(self):
        from datetime import datetime
        row = MagicMock(id=UUID("33333333-3333-3333-3333-333333333333"), key="h:x", is_active=True,
                        partner_id=self.PID, scopes=["talko:x"], audiences=["talko"], key_prefix="ck_live_ab",
                        description="d", expires_at=None, source="console", created_at=1735689600,
                        updated_at=datetime.now(), user_context=None)
        self.repo.generate_api_key.return_value = row
        out = await self.svc.issue_service_key(issuer_secret="s3cret", partner_id=self.PID, description="d",
                                               scopes=["talko:x"], audiences=["talko"], expires_at=None)
        assert out.key.startswith("ck_live_")
        kwargs = self.repo.generate_api_key.call_args.kwargs
        assert kwargs["stored_key"].startswith("h:") and kwargs["key_hash"] and out.key not in kwargs["stored_key"]

    async def test_revoke_requires_secret_and_reports_result(self):
        self.repo.revoke_api_key_by_id.return_value = MagicMock()
        assert await self.svc.revoke_service_key(issuer_secret="s3cret", partner_id=self.PID, key_id=self.PID)
        self.repo.revoke_api_key_by_id.return_value = None
        assert not await self.svc.revoke_service_key(issuer_secret="s3cret", partner_id=self.PID, key_id=self.PID)
        with pytest.raises(ApiKeyException):
            await self.svc.revoke_service_key(issuer_secret="bad", partner_id=self.PID, key_id=self.PID)


@pytest.mark.asyncio
class TestServiceKeysByEmail:
    PID = UUID("22222222-2222-2222-2222-222222222222")

    @pytest.fixture(autouse=True)
    def setup(self, monkeypatch):
        from src.config import settings as cfg
        monkeypatch.setattr(cfg, "service_key_issuer_secret", "s3cret")
        self.repo = AsyncMock()
        self.svc = ApiKeyService(
            api_key_repository=self.repo, console_service_logger=AsyncMock(spec=ConsoleServiceLogger),
            cache_helper=AsyncMock(), auth_service=AsyncMock(), user_repository=AsyncMock(),
        )

    async def test_partner_comes_from_the_users_email_not_a_guess(self):
        self.repo.get_partner_id_for_email.return_value = self.PID
        self.repo.list_api_keys_by_partner.return_value = []
        await self.svc.list_service_keys(issuer_secret="s3cret", partner_id=None, user_email="a@x.com")
        self.repo.get_partner_id_for_email.assert_awaited_once_with("a@x.com")
        self.repo.list_api_keys_by_partner.assert_awaited_once_with(self.PID)

    async def test_unknown_email_is_refused_never_defaulted(self):
        self.repo.get_partner_id_for_email.return_value = None
        with pytest.raises(ApiKeyException):
            await self.svc.list_service_keys(issuer_secret="s3cret", partner_id=None, user_email="nobody@x.com")
        with pytest.raises(ApiKeyException):
            await self.svc.revoke_service_key(issuer_secret="s3cret", partner_id=None, key_id=self.PID, user_email="")
        self.repo.generate_api_key.assert_not_called()

    async def test_list_hides_engine_mirror_rows(self):
        from datetime import datetime
        def row(src):
            return MagicMock(id=self.PID, key="h:x", is_active=True, partner_id=self.PID, scopes=[], audiences=["talko"],
                             key_prefix="p", description="d", expires_at=None, source=src, created_at=1,
                             updated_at=datetime.now(), user_context=None)
        self.repo.list_api_keys_by_partner.return_value = [row("console"), row("engine")]
        out = await self.svc.list_service_keys(issuer_secret="s3cret", partner_id=self.PID, user_email=None)
        assert len(out) == 1


@pytest.mark.asyncio
async def test_user_id_is_used_before_email(monkeypatch):
    from src.config import settings as cfg
    monkeypatch.setattr(cfg, "service_key_issuer_secret", "s3cret")
    repo = AsyncMock()
    pid, uid = UUID("22222222-2222-2222-2222-222222222222"), UUID("44444444-4444-4444-4444-444444444444")
    repo.get_partner_id_for_user_id.return_value = pid
    repo.list_api_keys_by_partner.return_value = []
    svc = ApiKeyService(api_key_repository=repo, console_service_logger=AsyncMock(spec=ConsoleServiceLogger),
                        cache_helper=AsyncMock(), auth_service=AsyncMock(), user_repository=AsyncMock())
    await svc.list_service_keys(issuer_secret="s3cret", partner_id=None, user_email="x@y.com", user_id=uid)
    repo.get_partner_id_for_user_id.assert_awaited_once_with(uid)
    repo.get_partner_id_for_email.assert_not_called()
    repo.get_partner_id_for_user_id.return_value = None
    with pytest.raises(ApiKeyException):  # a known id that resolves to nothing is refused, not retried by email
        await svc.list_service_keys(issuer_secret="s3cret", partner_id=None, user_email="x@y.com", user_id=uid)
