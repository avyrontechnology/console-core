from uuid import UUID
import pytest
from unittest.mock import AsyncMock, MagicMock
from src.components.api_key.repositories import ApiKeyRepository
from src.components.api_key.models import ApiKey


@pytest.mark.asyncio
class TestApiKeyRepository:

    @pytest.fixture(autouse=True)
    def setup_class(self, mock_session_factory, mock_logger):
        """Set up repository with mock session and logger."""
        self.api_key_repository = ApiKeyRepository(
            session_factory=mock_session_factory,
            console_service_logger=mock_logger
        )
        self.session = mock_session_factory.return_value.__aenter__.return_value
        self.mock_logger = mock_logger

    # ------------------------------------------------------------------------
    # generate_api_key
    # ------------------------------------------------------------------------
    async def test_generate_api_key_success(self):
        """Test successful API key generation."""
        mock_api_key = ApiKey(id= UUID("11111111-1111-1111-1111-111111111111"), partner_id= UUID("10101010-1010-1010-1010-101010101010"), is_active=True)

        self.session.commit = AsyncMock()
        self.session.refresh = AsyncMock()
        self.session.add = MagicMock()

        result = await self.api_key_repository.generate_api_key(UUID("10101010-1010-1010-1010-101010101010"), UUID("55555555-5555-5555-5555-555555555555"))

        self.session.add.assert_called_once()
        self.session.commit.assert_awaited()
        self.session.refresh.assert_awaited()
        self.mock_logger.info.assert_any_call(
            "API key generated successfully for partner_id: 10101010-1010-1010-1010-101010101010"
        )
        assert isinstance(result, ApiKey)

    async def test_generate_api_key_exception(self):
        """Test exception handling in generate_api_key."""
        self.session.commit = MagicMock(side_effect=Exception("Unexpected Error"))

        with pytest.raises(Exception, match="Unexpected Error"):
            await self.api_key_repository.generate_api_key(UUID("10101010-1010-1010-1010-101010101010"), UUID("55555555-5555-5555-5555-555555555555"))

        self.mock_logger.error.assert_called_with(
            "Error generating API key for partner_id=10101010-1010-1010-1010-101010101010: Unexpected Error"
        )

    # ------------------------------------------------------------------------
    # validate_api_key
    # ------------------------------------------------------------------------
    async def test_validate_api_key_success(self):
        """Test successful API key validation."""
        mock_api_key = ApiKey(id= UUID("11111111-1111-1111-1111-111111111111"), key="test123", is_active=True)

        mock_scalars = MagicMock()
        mock_scalars.first.return_value = mock_api_key
        mock_execute = MagicMock()
        mock_execute.scalars.return_value = mock_scalars

        self.session.execute = AsyncMock(return_value=mock_execute)

        result = await self.api_key_repository.validate_api_key("test123")

        assert result == mock_api_key
        self.mock_logger.info.assert_called_with("Validating API key: test123...")

    async def test_validate_api_key_not_found(self):
        """Test validate_api_key returns None if not found."""
        mock_scalars = MagicMock()
        mock_scalars.first.return_value = None
        mock_execute = MagicMock()
        mock_execute.scalars.return_value = mock_scalars

        self.session.execute = AsyncMock(return_value=mock_execute)

        result = await self.api_key_repository.validate_api_key("invalidkey")

        assert result is None
        self.mock_logger.info.assert_called_with("Validating API key: invalidkey...")

    async def test_validate_api_key_exception(self):
        """Test exception handling in validate_api_key."""
        self.session.execute = AsyncMock(side_effect=Exception("Query failed"))

        with pytest.raises(Exception, match="Query failed"):
            await self.api_key_repository.validate_api_key("key123")

        self.mock_logger.error.assert_called_with(
            "Unexpected error while validating API key=key123...: Query failed"
        )

    # ------------------------------------------------------------------------
    # get_active_api_key
    # ------------------------------------------------------------------------
    async def test_get_active_api_key_success(self):
        """Test successful retrieval of active API key."""
        mock_api_key = ApiKey(id= UUID("22222222-2222-2222-2222-222222222222"), partner_id= UUID("10101010-1010-1010-1010-101010101010"), is_active=True)

        mock_scalars = MagicMock()
        mock_scalars.first.return_value = mock_api_key
        mock_execute = MagicMock()
        mock_execute.scalars.return_value = mock_scalars
        self.session.execute = AsyncMock(return_value=mock_execute)

        result = await self.api_key_repository.get_active_api_key(UUID("10101010-1010-1010-1010-101010101010"))

        assert result == mock_api_key
        self.mock_logger.info.assert_any_call(
            "Successfully fetched active API key for partner_id: 10101010-1010-1010-1010-101010101010"
        )

    async def test_get_active_api_key_not_found(self):
        """Test get_active_api_key returns None if no key is found."""
        mock_scalars = MagicMock()
        mock_scalars.first.return_value = None
        mock_execute = MagicMock()
        mock_execute.scalars.return_value = mock_scalars
        self.session.execute = AsyncMock(return_value=mock_execute)

        result = await self.api_key_repository.get_active_api_key(UUID("99999999-9999-9999-9999-999999999999"))
        assert result is None
        self.mock_logger.info.assert_any_call(
            "Attempting to fetch active API key for partner_id: 99999999-9999-9999-9999-999999999999"
        )

    async def test_get_active_api_key_exception(self):
        """Test exception handling in get_active_api_key."""
        self.session.execute = AsyncMock(side_effect=Exception("DB error"))

        with pytest.raises(Exception, match="DB error"):
            await self.api_key_repository.get_active_api_key(UUID("10101010-1010-1010-1010-101010101010"))

        self.mock_logger.error.assert_called_with(
            "Error fetching API key for partner_id=10101010-1010-1010-1010-101010101010: DB error"
        )

    # ------------------------------------------------------------------------
    # inactivate_api_key
    # ------------------------------------------------------------------------
    async def test_inactivate_api_key_success(self):
        """Test successful inactivation of API key."""
        mock_api_key = ApiKey(id= UUID("33333333-3333-3333-3333-333333333333"), partner_id= UUID("20202020-2020-2020-2020-202020202020"), is_active=False)

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_api_key
        self.session.execute = AsyncMock(return_value=mock_result)
        self.session.commit = AsyncMock()

        result = await self.api_key_repository.inactivate_api_key(UUID("20202020-2020-2020-2020-202020202020"), UUID("55555555-5555-5555-5555-555555555555"))

        assert result is True
        self.session.commit.assert_awaited()
        self.mock_logger.info.assert_any_call(
            "API key for partner_id=20202020-2020-2020-2020-202020202020 successfully inactivated by user_id=55555555-5555-5555-5555-555555555555"
        )

    async def test_inactivate_api_key_not_found(self):
        """Test inactivate_api_key returns None when no active key found."""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        self.session.execute = AsyncMock(return_value=mock_result)

        result = await self.api_key_repository.inactivate_api_key(UUID("30303030-3030-3030-3030-303030303030"), UUID("77777777-7777-7777-7777-777777777777"))

        assert result is False
        self.mock_logger.warning.assert_called_with(
            "No active API key found for partner_id=30303030-3030-3030-3030-303030303030"
        )

    async def test_inactivate_api_key_exception(self):
        """Test exception handling in inactivate_api_key."""
        self.session.execute = AsyncMock(side_effect=Exception("Update failed"))

        with pytest.raises(Exception, match="Update failed"):
            await self.api_key_repository.inactivate_api_key(UUID("10101010-1010-1010-1010-101010101010"), UUID("11111111-1111-1111-1111-111111111111"))

        self.mock_logger.error.assert_called_with(
            "Unexpected error while inactivating API key for partner_id=10101010-1010-1010-1010-101010101010: Update failed"
        )

    # ------------------------------------------------------------------------
    # list_api_keys_by_partner (multi-key)
    # ------------------------------------------------------------------------
    async def test_list_api_keys_by_partner_success(self):
        """Returns every active key, not just .first() like get_active_api_key."""
        keys = [
            ApiKey(id=UUID("11111111-1111-1111-1111-111111111111"), partner_id=UUID("10101010-1010-1010-1010-101010101010"), is_active=True),
            ApiKey(id=UUID("22222222-2222-2222-2222-222222222222"), partner_id=UUID("10101010-1010-1010-1010-101010101010"), is_active=True),
        ]
        mock_scalars = MagicMock()
        mock_scalars.all.return_value = keys
        mock_execute = MagicMock()
        mock_execute.scalars.return_value = mock_scalars
        self.session.execute = AsyncMock(return_value=mock_execute)

        result = await self.api_key_repository.list_api_keys_by_partner(UUID("10101010-1010-1010-1010-101010101010"))

        assert result == keys

    async def test_list_api_keys_by_partner_exception(self):
        self.session.execute = AsyncMock(side_effect=Exception("DB error"))

        with pytest.raises(Exception, match="DB error"):
            await self.api_key_repository.list_api_keys_by_partner(UUID("10101010-1010-1010-1010-101010101010"))

        self.mock_logger.error.assert_called_with(
            "Error listing API keys for partner_id=10101010-1010-1010-1010-101010101010: DB error"
        )

    # ------------------------------------------------------------------------
    # revoke_api_key_by_id (multi-key)
    # ------------------------------------------------------------------------
    async def test_revoke_api_key_by_id_success(self):
        """Revokes exactly the targeted key, scoped to its own partner."""
        mock_api_key = ApiKey(id=UUID("33333333-3333-3333-3333-333333333333"), partner_id=UUID("20202020-2020-2020-2020-202020202020"), is_active=False)

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_api_key
        self.session.execute = AsyncMock(return_value=mock_result)
        self.session.commit = AsyncMock()
        self.session.refresh = AsyncMock()

        result = await self.api_key_repository.revoke_api_key_by_id(
            partner_id=UUID("20202020-2020-2020-2020-202020202020"),
            key_id=UUID("33333333-3333-3333-3333-333333333333"),
            current_user_id=UUID("55555555-5555-5555-5555-555555555555"),
        )

        assert result == mock_api_key
        self.session.commit.assert_awaited()
        self.session.refresh.assert_awaited_once_with(mock_api_key)
        self.mock_logger.info.assert_any_call(
            "API key id=33333333-3333-3333-3333-333333333333 for partner_id=20202020-2020-2020-2020-202020202020 revoked by user_id=55555555-5555-5555-5555-555555555555"
        )

    async def test_revoke_api_key_by_id_not_found(self):
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        self.session.execute = AsyncMock(return_value=mock_result)

        result = await self.api_key_repository.revoke_api_key_by_id(
            partner_id=UUID("30303030-3030-3030-3030-303030303030"),
            key_id=UUID("99999999-9999-9999-9999-999999999999"),
            current_user_id=UUID("77777777-7777-7777-7777-777777777777"),
        )

        assert result is None
        self.mock_logger.warning.assert_called_with(
            "No active API key id=99999999-9999-9999-9999-999999999999 found for partner_id=30303030-3030-3030-3030-303030303030"
        )

    async def test_revoke_api_key_by_id_exception(self):
        self.session.execute = AsyncMock(side_effect=Exception("Update failed"))

        with pytest.raises(Exception, match="Update failed"):
            await self.api_key_repository.revoke_api_key_by_id(
                partner_id=UUID("10101010-1010-1010-1010-101010101010"),
                key_id=UUID("11111111-1111-1111-1111-111111111111"),
                current_user_id=UUID("11111111-1111-1111-1111-111111111111"),
            )

        self.mock_logger.error.assert_called_with(
            "Unexpected error while revoking API key id=11111111-1111-1111-1111-111111111111 for partner_id=10101010-1010-1010-1010-101010101010: Update failed"
        )


@pytest.mark.asyncio
class TestValidateLookup:
    @pytest.fixture(autouse=True)
    def setup_class(self, mock_session_factory, mock_logger):
        self.repo = ApiKeyRepository(session_factory=mock_session_factory, console_service_logger=mock_logger)
        self.session = mock_session_factory.return_value.__aenter__.return_value
        result = MagicMock()
        result.scalars.return_value.first.return_value = None
        self.session.execute = AsyncMock(return_value=result)

    def _sql(self):
        return str(self.session.execute.call_args[0][0].compile(compile_kwargs={"literal_binds": True}))

    async def test_new_format_key_is_looked_up_by_hash_never_by_raw(self):
        from src.components.api_key.hashing import hash_api_key
        raw = "ck_live_secretvalue"
        await self.repo.validate_api_key(raw)
        sql = self._sql()
        assert hash_api_key(raw) in sql
        assert raw not in sql

    async def test_legacy_key_still_matches_on_key_column(self):
        await self.repo.validate_api_key("legacyhex123")
        assert "console_api_keys.key = 'legacyhex123'" in self._sql()

    async def test_expiry_is_enforced_for_both_formats(self):
        await self.repo.validate_api_key("legacyhex123")
        assert "expires_at" in self._sql()


@pytest.mark.asyncio
class TestEngineMirrorRepo:
    @pytest.fixture(autouse=True)
    def setup_class(self, mock_session_factory, mock_logger):
        self.repo = ApiKeyRepository(session_factory=mock_session_factory, console_service_logger=mock_logger)
        self.session = mock_session_factory.return_value.__aenter__.return_value
        self.session.commit = AsyncMock()
        self.session.refresh = AsyncMock()
        self.session.add = MagicMock()

    def _existing(self, row):
        result = MagicMock()
        result.scalars.return_value.first.return_value = row
        self.session.execute = AsyncMock(return_value=result)

    @pytest.mark.parametrize("presented", ["h:" + "a" * 64, "engine:key_123"])
    async def test_stored_placeholders_can_never_be_presented_as_credentials(self, presented):
        self.session.execute = AsyncMock()
        assert await self.repo.validate_api_key(presented) is None
        self.session.execute.assert_not_called()

    async def test_validation_only_matches_console_issued_rows(self):
        self._existing(None)
        await self.repo.validate_api_key("legacyhex123")
        sql = str(self.session.execute.call_args[0][0].compile(compile_kwargs={"literal_binds": True}))
        assert "console_api_keys.source = 'console'" in sql

    async def test_upsert_creates_engine_row_without_a_credential(self):
        self._existing(None)
        pid = UUID("10101010-1010-1010-1010-101010101010")
        await self.repo.upsert_engine_mirror("key_1", pid, "relay", "sk_live_ab12", ["calls:read"], None)
        row = self.session.add.call_args[0][0]
        assert row.source == "engine" and row.key == "engine:key_1"
        assert row.key_hash is None and row.is_active is True

    async def test_upsert_updates_existing_mirror_and_reactivates(self):
        row = ApiKey(key="engine:key_1", source="engine", is_active=False, revoked_at=5)
        self._existing(row)
        await self.repo.upsert_engine_mirror("key_1", UUID(int=1), "renamed", "p", ["a"], 9)
        self.session.add.assert_not_called()
        assert row.description == "renamed" and row.is_active is True and row.revoked_at is None

    async def test_revoke_marks_mirror_inactive_and_is_idempotent(self):
        row = ApiKey(key="engine:key_1", source="engine", is_active=True)
        self._existing(row)
        assert await self.repo.revoke_engine_mirror("key_1") is True
        assert row.is_active is False and row.revoked_at
        self._existing(None)
        assert await self.repo.revoke_engine_mirror("missing") is False

    def test_listener_skips_hashing_for_engine_rows(self):
        from src.components.api_key.models import _fill_key_hash
        row = ApiKey(key="engine:key_1", source="engine")
        _fill_key_hash(None, None, row)
        assert row.key_hash is None and row.key_prefix is None
