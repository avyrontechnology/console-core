from contextlib import AbstractContextManager
from typing import Callable, List, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.components.user_invite.models import PartnerInvite


class InviteRepository:
    def __init__(
        self,
        session_factory: Callable[..., AbstractContextManager[Session]],
    ) -> None:
        self.__session_factory = session_factory

    async def create(self, invite: PartnerInvite) -> PartnerInvite:
        async with self.__session_factory() as session:
            session.add(invite)
            await session.commit()
            await session.refresh(invite)
            return invite

    async def get_by_token_hash(self, token_hash: str) -> Optional[PartnerInvite]:
        async with self.__session_factory() as session:
            query = select(PartnerInvite).where(PartnerInvite.token_hash == token_hash)
            result = await session.execute(query)
            return result.scalars().first()

    async def get_by_id(self, invite_id: UUID, partner_id: UUID) -> Optional[PartnerInvite]:
        async with self.__session_factory() as session:
            query = select(PartnerInvite).where(
                PartnerInvite.id == invite_id, PartnerInvite.partner_id == partner_id
            )
            result = await session.execute(query)
            return result.scalars().first()

    async def get_pending_by_email(self, email: str, partner_id: UUID, now: int) -> Optional[PartnerInvite]:
        async with self.__session_factory() as session:
            query = select(PartnerInvite).where(
                PartnerInvite.email == email,
                PartnerInvite.partner_id == partner_id,
                PartnerInvite.accepted.is_(False),
                PartnerInvite.expires_at > now,
            )
            result = await session.execute(query)
            return result.scalars().first()

    async def list_by_partner(self, partner_id: UUID) -> List[PartnerInvite]:
        async with self.__session_factory() as session:
            query = (
                select(PartnerInvite)
                .where(PartnerInvite.partner_id == partner_id)
                .order_by(PartnerInvite.created_at.desc())
            )
            result = await session.execute(query)
            return list(result.scalars().all())

    async def mark_accepted(self, invite: PartnerInvite) -> PartnerInvite:
        async with self.__session_factory() as session:
            invite.accepted = True
            session.add(invite)
            await session.commit()
            await session.refresh(invite)
            return invite

    async def delete(self, invite: PartnerInvite) -> None:
        async with self.__session_factory() as session:
            merged = await session.merge(invite)
            await session.delete(merged)
            await session.commit()
