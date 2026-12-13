import hashlib
import secrets
from typing import Any, Dict, List, Optional
from uuid import UUID

from src.components.audit_log.schema import AuditLogSchema
from src.components.audit_log.services import AuditService
from src.components.auth.schema import UserData
from src.components.common.actions import AuditActions
from src.components.common.constants import CurrentUserMap
from src.components.common.datetime import DateTimeUtil
from src.components.user_invite.errors import (
    InviteAlreadyPendingError,
    InviteInvalidError,
    InviteNotFoundError,
)
from src.components.user_invite.models import PartnerInvite
from src.components.user_invite.repositories import InviteRepository

INVITE_TTL_MS = 7 * 24 * 60 * 60 * 1000


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class InviteService:
    def __init__(
        self,
        invite_repository: InviteRepository,
        audit_service: AuditService,
    ) -> None:
        self.__invite_repository = invite_repository
        self.__audit_service = audit_service

    async def create_invite(
        self,
        current_user: Dict[str, Any],
        email: str,
        role_id: UUID,
        name: Optional[str] = None,
    ) -> tuple[PartnerInvite, str]:
        partner_id = current_user[CurrentUserMap.PARTNER_ID]
        now = int(DateTimeUtil.get_current_time())

        existing = await self.__invite_repository.get_pending_by_email(email, partner_id, now)
        if existing is not None:
            raise InviteAlreadyPendingError(f"An active invite already exists for {email}")

        token = secrets.token_urlsafe(32)
        invite = PartnerInvite(
            email=email,
            name=name,
            partner_id=partner_id,
            role_id=role_id,
            invited_by=current_user.get(CurrentUserMap.USER_ID),
            token_hash=_hash_token(token),
            expires_at=now + INVITE_TTL_MS,
        )
        invite = await self.__invite_repository.create(invite)

        await self.__audit_service.log_action(
            AuditLogSchema(
                action=AuditActions.create,
                resource="PartnerInvite",
                resource_id=invite.id,
                performed_by=current_user.get(CurrentUserMap.USER_ID),
                details=f"Invited {email} to partner {partner_id}",
            )
        )
        return invite, token

    async def list_invites(self, current_user: Dict[str, Any]) -> List[PartnerInvite]:
        partner_id = current_user[CurrentUserMap.PARTNER_ID]
        return await self.__invite_repository.list_by_partner(partner_id)

    async def revoke_invite(self, current_user: Dict[str, Any], invite_id: UUID) -> None:
        partner_id = current_user[CurrentUserMap.PARTNER_ID]
        invite = await self.__invite_repository.get_by_id(invite_id, partner_id)
        if invite is None:
            raise InviteNotFoundError("Invite not found")

        await self.__invite_repository.delete(invite)
        await self.__audit_service.log_action(
            AuditLogSchema(
                action=AuditActions.revoke,
                resource="PartnerInvite",
                resource_id=invite_id,
                performed_by=current_user.get(CurrentUserMap.USER_ID),
                details=f"Revoked invite for {invite.email}",
            )
        )

    async def accept_invite(
        self,
        token: str,
        name: Optional[str],
        password: str,
        phone_number: str,
        auth_service: Any,
        user_repository: Any,
        partner_repository: Any,
        location_service: Any,
        partner_config_service: Any,
    ) -> Any:
        invite = await self.__invite_repository.get_by_token_hash(_hash_token(token))
        now = int(DateTimeUtil.get_current_time())
        if invite is None or invite.accepted or invite.expires_at < now:
            raise InviteInvalidError("Invite is invalid, expired, or already used")

        user_data = UserData(
            name=name or invite.name or "",
            email=invite.email,
            phone_number=phone_number,
            password=password,
            partner_id=invite.partner_id,
            role_id=invite.role_id,
        )
        user = await auth_service.sing_up(
            user_data,
            services=None,
            user_repository=user_repository,
            partner_repository=partner_repository,
            location_service=location_service,
            partner_config_service=partner_config_service,
        )
        await self.__invite_repository.mark_accepted(invite)
        return user
