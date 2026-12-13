from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest

from src.components.common.constants import CurrentUserMap
from src.components.user_invite.errors import (
    InviteAlreadyPendingError,
    InviteInvalidError,
    InviteNotFoundError,
)
from src.components.user_invite.service import InviteService


@pytest.mark.asyncio
class TestInviteService:

    @pytest.fixture(autouse=True)
    def setup_method(self):
        self.invite_repository_mock = AsyncMock()
        self.audit_service_mock = AsyncMock()
        self.service = InviteService(
            invite_repository=self.invite_repository_mock,
            audit_service=self.audit_service_mock,
        )
        self.partner_id = UUID("10110110-1101-1011-0110-110110110110")
        self.actor_id = UUID("11111111-1111-1111-1111-111111111111")
        self.current_user = {
            CurrentUserMap.PARTNER_ID: self.partner_id,
            CurrentUserMap.USER_ID: self.actor_id,
        }

    async def test_create_invite_success(self):
        self.invite_repository_mock.get_pending_by_email.return_value = None
        created = SimpleNamespace(id=UUID("22222222-2222-2222-2222-222222222222"))
        self.invite_repository_mock.create.return_value = created

        invite, token = await self.service.create_invite(
            current_user=self.current_user,
            email="new@example.com",
            role_id=UUID("33333333-3333-3333-3333-333333333333"),
        )

        assert invite is created
        assert isinstance(token, str) and len(token) > 10
        self.invite_repository_mock.create.assert_awaited_once()
        self.audit_service_mock.log_action.assert_awaited_once()

    async def test_create_invite_rejects_duplicate_pending(self):
        self.invite_repository_mock.get_pending_by_email.return_value = SimpleNamespace(id="existing")

        with pytest.raises(InviteAlreadyPendingError):
            await self.service.create_invite(
                current_user=self.current_user,
                email="dupe@example.com",
                role_id=UUID("33333333-3333-3333-3333-333333333333"),
            )
        self.invite_repository_mock.create.assert_not_awaited()

    async def test_list_invites_scopes_by_partner(self):
        await self.service.list_invites(current_user=self.current_user)
        self.invite_repository_mock.list_by_partner.assert_awaited_once_with(self.partner_id)

    async def test_revoke_invite_success(self):
        invite = SimpleNamespace(id=UUID("22222222-2222-2222-2222-222222222222"), email="x@example.com")
        self.invite_repository_mock.get_by_id.return_value = invite

        await self.service.revoke_invite(current_user=self.current_user, invite_id=invite.id)

        self.invite_repository_mock.delete.assert_awaited_once_with(invite)
        self.audit_service_mock.log_action.assert_awaited_once()

    async def test_revoke_invite_not_found(self):
        self.invite_repository_mock.get_by_id.return_value = None

        with pytest.raises(InviteNotFoundError):
            await self.service.revoke_invite(
                current_user=self.current_user, invite_id=UUID("22222222-2222-2222-2222-222222222222")
            )
        self.invite_repository_mock.delete.assert_not_awaited()

    async def test_accept_invite_success(self):
        invite = SimpleNamespace(
            id=UUID("22222222-2222-2222-2222-222222222222"),
            email="invitee@example.com",
            name="Invitee",
            partner_id=self.partner_id,
            role_id=UUID("33333333-3333-3333-3333-333333333333"),
            accepted=False,
            expires_at=99999999999999,
        )
        self.invite_repository_mock.get_by_token_hash.return_value = invite
        created_user = SimpleNamespace(id=UUID("44444444-4444-4444-4444-444444444444"))
        auth_service = AsyncMock()
        auth_service.sing_up = AsyncMock(return_value=created_user)

        user = await self.service.accept_invite(
            token="raw-token",
            name=None,
            password="Str0ng!Pass",
            phone_number="+919988776655",
            auth_service=auth_service,
            user_repository=MagicMock(),
            partner_repository=MagicMock(),
            location_service=MagicMock(),
            partner_config_service=MagicMock(),
        )

        assert user is created_user
        auth_service.sing_up.assert_awaited_once()
        self.invite_repository_mock.mark_accepted.assert_awaited_once_with(invite)

    async def test_accept_invite_rejects_unknown_token(self):
        self.invite_repository_mock.get_by_token_hash.return_value = None

        with pytest.raises(InviteInvalidError):
            await self.service.accept_invite(
                token="bogus",
                name=None,
                password="Str0ng!Pass",
                phone_number="+919988776655",
                auth_service=AsyncMock(),
                user_repository=MagicMock(),
                partner_repository=MagicMock(),
                location_service=MagicMock(),
                partner_config_service=MagicMock(),
            )

    async def test_accept_invite_rejects_already_accepted(self):
        invite = SimpleNamespace(accepted=True, expires_at=99999999999999)
        self.invite_repository_mock.get_by_token_hash.return_value = invite

        with pytest.raises(InviteInvalidError):
            await self.service.accept_invite(
                token="used-token",
                name=None,
                password="Str0ng!Pass",
                phone_number="+919988776655",
                auth_service=AsyncMock(),
                user_repository=MagicMock(),
                partner_repository=MagicMock(),
                location_service=MagicMock(),
                partner_config_service=MagicMock(),
            )

    async def test_accept_invite_rejects_expired(self):
        invite = SimpleNamespace(accepted=False, expires_at=1)
        self.invite_repository_mock.get_by_token_hash.return_value = invite

        with pytest.raises(InviteInvalidError):
            await self.service.accept_invite(
                token="expired-token",
                name=None,
                password="Str0ng!Pass",
                phone_number="+919988776655",
                auth_service=AsyncMock(),
                user_repository=MagicMock(),
                partner_repository=MagicMock(),
                location_service=MagicMock(),
                partner_config_service=MagicMock(),
            )
