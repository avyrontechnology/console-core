import time
from uuid import UUID
from contextlib import AbstractContextManager
from typing import Callable, List

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from src.components.api_key.hashing import engine_mirror_key, hash_api_key, is_central_key, is_reserved_stored_value
from src.components.api_key.models import ApiKey
from src.loggers.console_service_logger import ConsoleServiceLogger


class ApiKeyRepository:
    def __init__(
        self,
        session_factory: Callable[..., AbstractContextManager[AsyncSession]],
        console_service_logger: ConsoleServiceLogger,
    ) -> None:
        self.__session_factory: Callable[..., AbstractContextManager[AsyncSession]] = (
            session_factory
        )
        self.__console_service_logger: ConsoleServiceLogger = console_service_logger

    async def generate_api_key(
        self,
        partner_id: UUID,
        current_user_id: UUID,
        scopes: list | None = None,
        user_context: dict | None = None,
        expires_at: int | None = None,
        description: str | None = None,
        audiences: list | None = None,
        stored_key: str | None = None,
        key_hash: str | None = None,
        key_prefix: str | None = None,
    ):
        """
        Generate and insert a new API key for a partner.
        """
        try:
            async with self.__session_factory() as session:
                self.__console_service_logger.info(
                    f"Attempting to generate API key for partner_id: {partner_id}"
                )

                api_key = ApiKey(
                    partner_id=partner_id,
                    is_active=True,
                    created_by=current_user_id,
                    scopes=scopes,
                    user_context=user_context,
                    expires_at=expires_at,
                    description=description,
                    audiences=audiences,
                )
                if stored_key is not None:
                    api_key.key = stored_key
                    api_key.key_hash = key_hash
                    api_key.key_prefix = key_prefix

                session.add(api_key)
                await session.commit()
                await session.refresh(api_key)

                self.__console_service_logger.info(
                    f"API key generated successfully for partner_id: {partner_id}"
                )

                return api_key

        except Exception as ex:
            self.__console_service_logger.error(
                f"Error generating API key for partner_id={partner_id}: {str(ex)}"
            )
            raise

    async def validate_api_key(self, key: str):
        """
        Validate if the provided API key is valid (exists and active).
        If valid, return the API key details; otherwise, return None.
        """
        try:
            async with self.__session_factory() as session:
                self.__console_service_logger.info(
                    f"Validating API key: {key[:10]}..."  # log partially for safety
                )

                # Fetch the API key and ensure it’s active and not deleted.
                # New-format keys are looked up by hash only (the raw key is never stored).
                if is_central_key(key):
                    match = ApiKey.key_hash == hash_api_key(key)
                elif is_reserved_stored_value(key):
                    # Stored placeholders are not credentials; never match them as a raw key.
                    return None
                else:
                    match = ApiKey.key == key
                now_ms = int(time.time() * 1000)
                result = await session.execute(
                    select(ApiKey).where(
                        match,
                        ApiKey.source == "console",  # engine mirrors are view-only, never valid here
                        ApiKey.is_active == True,
                        or_(ApiKey.expires_at.is_(None), ApiKey.expires_at > now_ms),
                    )
                )
                api_key_obj = result.scalars().first()

                return api_key_obj

        except Exception as ex:
            self.__console_service_logger.error(
                f"Unexpected error while validating API key={key[:10]}...: {str(ex)}"
            )
            raise

    async def get_active_api_key(self, partner_id: UUID) -> ApiKey:
        """
        Retrieve the active API key for the given partner.
        Returns the ApiKey ORM object if found, otherwise None.
        """
        try:
            async with self.__session_factory() as session:
                self.__console_service_logger.info(
                    f"Attempting to fetch active API key for partner_id: {partner_id}"
                )

                result = await session.execute(
                    select(ApiKey).where(
                        ApiKey.partner_id == partner_id,
                        ApiKey.is_active == True,
                        ApiKey.source == "console",
                    )
                )

                api_key_obj = result.scalars().first()

                self.__console_service_logger.info(
                    f"Successfully fetched active API key for partner_id: {partner_id}"
                )
                return api_key_obj

        except Exception as ex:
            self.__console_service_logger.error(
                f"Error fetching API key for partner_id={partner_id}: {str(ex)}"
            )
            raise

    async def inactivate_api_key(self, partner_id: UUID, current_user_id: UUID) -> bool:
        """
        Mark the given API key as inactive (soft delete style) and record who updated it.
        """
        try:
            async with self.__session_factory() as session:
                self.__console_service_logger.info(
                    f"Attempting to inactivate API key for partner_id={partner_id} by user_id={current_user_id}"
                )

                # Update query
                stmt = (
                    update(ApiKey)
                    .where(ApiKey.partner_id == partner_id, ApiKey.is_active.is_(True), ApiKey.source == "console")
                    .values(is_active=False, updated_by=current_user_id)
                    .returning(ApiKey)
                )

                result = await session.execute(stmt)
                api_key = result.scalar_one_or_none()

                if not api_key:
                    self.__console_service_logger.warning(
                        f"No active API key found for partner_id={partner_id}"
                    )
                    return False

                await session.commit()

                self.__console_service_logger.info(
                    f"API key for partner_id={partner_id} successfully inactivated by user_id={current_user_id}"
                )

                return True
        except Exception as ex:
            self.__console_service_logger.error(
                f"Unexpected error while inactivating API key for partner_id={partner_id}: {str(ex)}"
            )
            raise

    async def update_active_api_key_metadata(
        self,
        partner_id: UUID,
        current_user_id: UUID | None,
        scopes: list | None = None,
        user_context: dict | None = None,
        expires_at: int | None = None,
    ):
        """
        Update ``scopes`` / ``user_context`` on the partner's active API key
        in place (no rotation). A field passed as ``None`` is left untouched;
        pass ``[]`` / ``{}`` to clear it.

        Returns the updated ApiKey row, or ``None`` if there is no active key.
        """
        try:
            async with self.__session_factory() as session:
                self.__console_service_logger.info(
                    f"Attempting to update API key metadata for partner_id={partner_id}"
                )

                values: dict = {"updated_by": current_user_id}
                if scopes is not None:
                    values["scopes"] = scopes
                if user_context is not None:
                    values["user_context"] = user_context
                if expires_at is not None:
                    values["expires_at"] = expires_at

                stmt = (
                    update(ApiKey)
                    .where(ApiKey.partner_id == partner_id, ApiKey.is_active.is_(True), ApiKey.source == "console")
                    .values(**values)
                    .returning(ApiKey)
                )

                result = await session.execute(stmt)
                api_key = result.scalar_one_or_none()

                if not api_key:
                    self.__console_service_logger.warning(
                        f"No active API key found for partner_id={partner_id}"
                    )
                    return None

                await session.commit()
                # ``expire_on_commit`` is on, so re-populate the instance while
                # it is still bound to the session — otherwise the caller hits
                # DetachedInstanceError when serialising it after the session
                # closes (same pattern as ``generate_api_key``).
                await session.refresh(api_key)

                self.__console_service_logger.info(
                    f"API key metadata updated for partner_id={partner_id}"
                )
                return api_key
        except Exception as ex:
            self.__console_service_logger.error(
                f"Unexpected error while updating API key metadata for "
                f"partner_id={partner_id}: {str(ex)}"
            )
            raise

    async def get_partner_id_for_user_id(self, user_id: UUID) -> UUID | None:
        """The partner an active console user (by id) belongs to, or None."""
        from src.components.user.models import User

        async with self.__session_factory() as session:
            result = await session.execute(
                select(User.partner_id).where(
                    User.id == user_id, User.is_deleted.is_(False), User.is_active.is_(True)
                )
            )
            return result.scalars().first()

    async def get_partner_id_for_email(self, email: str) -> UUID | None:
        """The partner an active console user belongs to, or None if no such user."""
        from sqlalchemy import func

        from src.components.user.models import User

        async with self.__session_factory() as session:
            result = await session.execute(
                select(User.partner_id).where(
                    func.lower(User.email) == (email or "").strip().lower(),
                    User.is_deleted.is_(False),
                    User.is_active.is_(True),
                )
            )
            return result.scalars().first()

    async def list_api_keys_by_partner(self, partner_id: UUID) -> List[ApiKey]:
        """
        List every active API key for a partner (multi-key: unlike
        ``get_active_api_key``, does not assume there is only one).
        """
        try:
            async with self.__session_factory() as session:
                self.__console_service_logger.info(
                    f"Listing active API keys for partner_id: {partner_id}"
                )

                result = await session.execute(
                    select(ApiKey).where(
                        ApiKey.partner_id == partner_id,
                        ApiKey.is_active == True,
                    )
                )

                return list(result.scalars().all())

        except Exception as ex:
            self.__console_service_logger.error(
                f"Error listing API keys for partner_id={partner_id}: {str(ex)}"
            )
            raise

    async def revoke_api_key_by_id(
        self, partner_id: UUID, key_id: UUID, current_user_id: UUID
    ) -> ApiKey | None:
        """
        Mark one specific key (by id) inactive, scoped to its owning partner
        so a caller can never revoke another partner's key. Unlike
        ``inactivate_api_key`` (single-key, partner-wide), this targets one
        row among potentially several active keys.
        """
        try:
            async with self.__session_factory() as session:
                self.__console_service_logger.info(
                    f"Attempting to revoke API key id={key_id} for partner_id={partner_id}"
                )

                stmt = (
                    update(ApiKey)
                    .where(
                        ApiKey.id == key_id,
                        ApiKey.partner_id == partner_id,
                        ApiKey.is_active.is_(True),
                        # Engine mirrors are view-only: revoking one here would not stop the engine key.
                        ApiKey.source == "console",
                    )
                    .values(is_active=False, updated_by=current_user_id)
                    .returning(ApiKey)
                )

                result = await session.execute(stmt)
                api_key = result.scalar_one_or_none()

                if not api_key:
                    self.__console_service_logger.warning(
                        f"No active API key id={key_id} found for partner_id={partner_id}"
                    )
                    return None

                await session.commit()
                # expire_on_commit is on — refresh while still session-bound,
                # same as update_active_api_key_metadata, or callers hit
                # DetachedInstanceError serializing it post-commit.
                await session.refresh(api_key)

                self.__console_service_logger.info(
                    f"API key id={key_id} for partner_id={partner_id} revoked by user_id={current_user_id}"
                )

                return api_key
        except Exception as ex:
            self.__console_service_logger.error(
                f"Unexpected error while revoking API key id={key_id} for partner_id={partner_id}: {str(ex)}"
            )
            raise

    async def generated_api_key_while_partner_onboarding(
        self,
        partner_id: UUID,
    ):
        """
        Generate and insert a new API key for a partner.
        """
        try:
            async with self.__session_factory() as session:
                self.__console_service_logger.info(
                    f"Attempting to generate API key for partner_id: {partner_id}"
                )

                api_key = ApiKey(
                    partner_id=partner_id,
                    is_active=True,
                )

                session.add(api_key)
                await session.commit()
                await session.refresh(api_key)

                self.__console_service_logger.info(
                    f"API key generated successfully for partner_id: {partner_id}"
                )

                return api_key

        except Exception as ex:
            self.__console_service_logger.error(
                f"Error generating API key for partner_id={partner_id}: {str(ex)}"
            )

    async def upsert_engine_mirror(
        self,
        external_id: str,
        partner_id: UUID,
        description: str | None,
        key_prefix: str | None,
        scopes: list | None,
        expires_at: int | None,
    ) -> ApiKey:
        """Create or update the view-only row mirroring one OtobaAI engine key.

        Keyed on ``engine:<external_id>`` and always ``source="engine"``, so it can
        never overwrite a console-issued key and is never accepted by validation.
        """
        stored = engine_mirror_key(external_id)
        async with self.__session_factory() as session:
            existing = (
                await session.execute(
                    select(ApiKey).where(ApiKey.key == stored, ApiKey.source == "engine")
                )
            ).scalars().first()
            if existing is not None:
                existing.description = description
                existing.key_prefix = key_prefix
                existing.scopes = scopes
                existing.expires_at = expires_at
                existing.is_active = True
                existing.revoked_at = None
                row = existing
            else:
                row = ApiKey(
                    key=stored,
                    key_hash=None,
                    key_prefix=key_prefix,
                    partner_id=partner_id,
                    is_active=True,
                    source="engine",
                    description=description,
                    scopes=scopes,
                    expires_at=expires_at,
                )
                session.add(row)
            await session.commit()
            await session.refresh(row)
            self.__console_service_logger.info(f"Engine key mirror upserted external_id={external_id}")
            return row

    async def revoke_engine_mirror(self, external_id: str) -> bool:
        """Mark a mirror row revoked. Returns False if there was none (idempotent)."""
        stored = engine_mirror_key(external_id)
        async with self.__session_factory() as session:
            row = (
                await session.execute(
                    select(ApiKey).where(ApiKey.key == stored, ApiKey.source == "engine")
                )
            ).scalars().first()
            if row is None:
                return False
            row.is_active = False
            row.revoked_at = int(time.time() * 1000)
            await session.commit()
            self.__console_service_logger.info(f"Engine key mirror revoked external_id={external_id}")
            return True

