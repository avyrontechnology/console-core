import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import timedelta
from typing import Any, Dict, Optional
from uuid import UUID

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from src.components.auth.constant import (
    AuthExceptionMsg,
    ServiceKeys,
    TokenKeys,
    UserHierarchyLevel,
)
from src.components.auth.error import OtpMediumMissing
from src.components.auth.models import Role
from src.components.auth.schema import UserData
from src.components.auth.util import AuthUtility
from src.components.cache import Keys as CacheKeys
from src.components.cache.helper import CacheHelper
from src.components.common.datetime import DateTimeUtil
from src.components.location.services import LocationService
from src.components.onboarding.constants import (
    DEFAULT_PROVISIONING_STEPS,
    OnboardingConfig,
    OnboardingStatus,
    OnboardingStep,
)
from src.components.onboarding.mailer import send_onboarding_otp_email
from src.components.onboarding.schemas import (
    OnboardingCompleteRequest,
    OnboardingFocusRequest,
    OnboardingProfileRequest,
    OnboardingReferralRequest,
)
from src.components.partner.constant import PartnerStatus, TrialPartnerConstant
from src.components.partner.models import Partner
from src.components.partner_config.constants import (
    PartnerConfigEnum,
    SubscriptionModeEnum,
)
from src.components.partner_config.models import PartnerConfig
from src.components.session_mangement.services import UserSessionService
from src.components.user.models import User
from src.components.user_config.models import UserConfig
from src.components.user_metadata.models import UserMetadata
from src.components.wallet.errors import WalletAlreadyExistsError
from src.components.wallet.services import WalletService
from src.core.environment import ENV
from src.exceptions import AuthException
from src.loggers.console_service_logger import ConsoleServiceLogger


class OnboardingNotFoundError(Exception):
    """Raised when no pending onboarding signup exists or has expired."""


class OnboardingConflictError(Exception):
    """Raised when email, workspace name, or phone already exists."""


class OnboardingRateLimitError(Exception):
    """Raised when OTP resend cooldown or attempt limits are exceeded."""


def _otp_digest(email: str, otp: str) -> str:
    secret = (ENV.SECRET_KEY or "otoba-onboarding-otp").encode("utf-8")
    msg = f"{email.strip().lower()}:{otp.strip()}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def _generate_otp() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def _pending_key(email: str) -> str:
    return f"{OnboardingConfig.PENDING_KEY_PREFIX}{email.strip().lower()}"


def _meta_key(user_id: UUID) -> str:
    return f"{OnboardingConfig.METADATA_KEY_PREFIX}{user_id}"


def _split_first_name(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    parts = name.strip().split()
    return parts[0] if parts else None


def _default_onboarding_state() -> dict:
    return {
        "current_step": OnboardingStep.PROFILE.value,
        "status": OnboardingStatus.IN_PROGRESS.value,
        "agent_focus": None,
        "agent_focus_custom": None,
        "referral_source": None,
        "referral_source_other": None,
        "provisioning_steps": [],
        "draft_agent_id": None,
        "starter_kb_id": None,
        "entry_action": None,
    }


def _serialize_user_summary(user: User) -> dict:
    return {
        "id": str(user.id),
        "name": user.name,
        "first_name": _split_first_name(user.name),
        "email": str(user.email),
        "designation": user.designation,
        "phone_number": user.phone_number,
        "alternate_phone_number": user.alternate_phone_number,
        "country_id": str(user.country_id) if user.country_id else None,
        "state_id": str(user.state_id) if user.state_id else None,
        "city_id": str(user.city_id) if user.city_id else None,
        "cloud_agent_number": user.cloud_agent_number,
        "is_email_verified": bool(user.is_email_verified),
        "is_obotaai_enabled": True,
        "is_walkthrough_completed": bool(user.is_walkthrough_completed),
        "walkthrough_status": "completed" if user.is_walkthrough_completed else "pending",
    }


class OnboardingService:
    """Self-serve password + OTP onboarding flow.

    Guarantees no Partner, User, or Wallet row is created until the user
    successfully verifies their email OTP. Uses the exact mandatory
    ``workspace_name`` supplied at signup (never derived from email or name).
    """

    def __init__(
        self,
        session_factory,
        cache_helper: CacheHelper,
        auth_utility: AuthUtility,
        user_session_service: UserSessionService,
        location_service: LocationService,
        wallet_service: WalletService,
        logger: ConsoleServiceLogger,
    ):
        self.__session_factory = session_factory
        self.__cache = cache_helper
        self.__auth_utility = auth_utility
        self.__user_session_service = user_session_service
        self.__location_service = location_service
        self.__wallet_service = wallet_service
        self.__logger = logger

    # ------------------------------------------------------------------
    # Step 1: /do_signup (no partner_id) -> store pending signup in Redis
    # ------------------------------------------------------------------

    async def start_signup(self, user_data: UserData) -> dict:
        workspace_name = (user_data.workspace_name or "").strip()
        if len(workspace_name) < 2:
            raise ValueError("Workspace name is required and must be at least 2 characters.")

        email = str(user_data.email).strip().lower()

        if user_data.country_id or user_data.state_id or user_data.city_id:
            await self.__location_service.validate_location_hierarchy(
                user_data.country_id,
                user_data.state_id,
                user_data.city_id,
            )

        await self._check_signup_conflicts(
            email=email,
            workspace_name=workspace_name,
            phone_number=user_data.phone_number,
            alternate_phone_number=user_data.alternate_phone_number,
        )

        hashed_password = await self.__auth_utility.get_password_hash(user_data.password)
        otp = _generate_otp()
        now_s = int(time.time())

        pending_payload = {
            "name": user_data.name.strip(),
            "email": email,
            "workspace_name": workspace_name,
            "hashed_password": hashed_password,
            "designation": user_data.designation,
            "phone_number": user_data.phone_number,
            "alternate_phone_number": user_data.alternate_phone_number,
            "country_id": str(user_data.country_id) if user_data.country_id else None,
            "state_id": str(user_data.state_id) if user_data.state_id else None,
            "city_id": str(user_data.city_id) if user_data.city_id else None,
            "cloud_agent_number": user_data.cloud_agent_number,
            "otp_digest": _otp_digest(email, otp),
            "attempts": 0,
            "resend_count": 0,
            "last_sent_at": now_s,
            "expires_at": now_s + OnboardingConfig.OTP_TTL_SECONDS,
        }

        await self.__cache.set_cache(
            key=_pending_key(email),
            value=pending_payload,
            ttl=OnboardingConfig.OTP_TTL_SECONDS,
        )

        try:
            await send_onboarding_otp_email(email, otp, workspace_name, self.__logger)
        except OtpMediumMissing:
            await self.__cache.delete_cache(_pending_key(email))
            raise

        self.__logger.info(
            f"Pending onboarding signup stored for {email} (workspace={workspace_name})"
        )
        return {
            "email": email,
            "workspace_name": workspace_name,
            "otp_expires_in_seconds": OnboardingConfig.OTP_TTL_SECONDS,
            "resend_cooldown_seconds": OnboardingConfig.RESEND_COOLDOWN_SECONDS,
            "current_step": OnboardingStep.VERIFY_EMAIL.value,
        }

    # ------------------------------------------------------------------
    # Step 2a: /onboarding/resend-otp
    # ------------------------------------------------------------------

    async def resend_otp(self, work_email: str) -> dict:
        email = work_email.strip().lower()
        key = _pending_key(email)
        pending = await self.__cache.get_cache(key)
        if not pending or not isinstance(pending, dict):
            raise OnboardingNotFoundError("No pending signup found for this email.")

        now_s = int(time.time())
        elapsed = now_s - int(pending.get("last_sent_at", 0))
        if elapsed < OnboardingConfig.RESEND_COOLDOWN_SECONDS:
            wait = OnboardingConfig.RESEND_COOLDOWN_SECONDS - elapsed
            raise OnboardingRateLimitError(
                f"Please wait {wait} seconds before requesting another code."
            )

        resend_count = int(pending.get("resend_count", 0))
        if resend_count >= OnboardingConfig.MAX_RESEND_COUNT:
            raise OnboardingRateLimitError(
                "Maximum resend attempts reached. Please start signup again."
            )

        otp = _generate_otp()
        pending["otp_digest"] = _otp_digest(email, otp)
        pending["attempts"] = 0
        pending["resend_count"] = resend_count + 1
        pending["last_sent_at"] = now_s
        pending["expires_at"] = now_s + OnboardingConfig.OTP_TTL_SECONDS

        await self.__cache.set_cache(
            key=key,
            value=pending,
            ttl=OnboardingConfig.OTP_TTL_SECONDS,
        )
        await send_onboarding_otp_email(
            email, otp, pending["workspace_name"], self.__logger
        )

        return {
            "email": email,
            "otp_expires_in_seconds": OnboardingConfig.OTP_TTL_SECONDS,
            "resend_cooldown_seconds": OnboardingConfig.RESEND_COOLDOWN_SECONDS,
            "resend_count": pending["resend_count"],
        }

    # ------------------------------------------------------------------
    # Step 2b: /onboarding/verify-email -> atomic Partner + Admin User + Wallet
    # ------------------------------------------------------------------

    async def verify_email_and_provision(
        self, request: Request, work_email: str, otp: str
    ) -> dict:
        email = work_email.strip().lower()
        key = _pending_key(email)
        pending = await self.__cache.get_cache(key)
        if not pending or not isinstance(pending, dict):
            raise OnboardingNotFoundError("No pending signup found for this email.")

        now_s = int(time.time())
        if now_s > int(pending.get("expires_at", 0)):
            await self.__cache.delete_cache(key)
            raise OnboardingNotFoundError("Verification code expired. Please sign up again.")

        attempts = int(pending.get("attempts", 0))
        if attempts >= OnboardingConfig.MAX_OTP_ATTEMPTS:
            await self.__cache.delete_cache(key)
            raise OnboardingRateLimitError(
                "Too many invalid attempts. Please start signup again."
            )

        expected_digest = str(pending.get("otp_digest", ""))
        provided_digest = _otp_digest(email, otp)
        if not hmac.compare_digest(expected_digest, provided_digest):
            pending["attempts"] = attempts + 1
            remaining_ttl = max(1, int(pending.get("expires_at", now_s)) - now_s)
            if pending["attempts"] >= OnboardingConfig.MAX_OTP_ATTEMPTS:
                await self.__cache.delete_cache(key)
                raise OnboardingRateLimitError(
                    "Too many invalid attempts. Please start signup again."
                )
            await self.__cache.set_cache(key=key, value=pending, ttl=remaining_ttl)
            raise AuthException("Invalid verification code.")

        workspace_name = pending["workspace_name"]
        await self._check_signup_conflicts(
            email=email,
            workspace_name=workspace_name,
            phone_number=pending.get("phone_number"),
            alternate_phone_number=pending.get("alternate_phone_number"),
        )

        onboarding_state = _default_onboarding_state()
        async with self.__session_factory() as session:
            try:
                role_result = await session.execute(
                    select(Role)
                    .where(
                        Role.hierarchy == UserHierarchyLevel.ADMIN_LEVEL_HIERARCHY,
                        Role.partner_id.is_(None),
                        Role.is_deleted.is_(False),
                    )
                    .limit(1)
                )
                admin_role = role_result.scalar_one_or_none()
                if not admin_role:
                    raise AuthException("Default admin role is not configured.")

                partner = Partner(
                    name=workspace_name,
                    company_legal_name=workspace_name,
                    active_license=TrialPartnerConstant.ALLOWED_USER,
                    partner_status=PartnerStatus.ACTIVE,
                    is_active=True,
                    is_deleted=False,
                    is_internal=False,
                )
                session.add(partner)
                await session.flush()

                user = User(
                    name=pending["name"],
                    email=email,
                    hashed_password=pending["hashed_password"],
                    partner_id=partner.id,
                    role_id=admin_role.id,
                    parent_id=None,
                    designation=pending.get("designation"),
                    phone_number=pending.get("phone_number"),
                    alternate_phone_number=pending.get("alternate_phone_number"),
                    country_id=UUID(pending["country_id"]) if pending.get("country_id") else None,
                    state_id=UUID(pending["state_id"]) if pending.get("state_id") else None,
                    city_id=UUID(pending["city_id"]) if pending.get("city_id") else None,
                    cloud_agent_number=pending.get("cloud_agent_number"),
                    is_active=True,
                    is_admin=True,
                    is_internal=False,
                    is_email_verified=True,
                    is_walkthrough_completed=False,
                )
                session.add(user)
                await session.flush()

                session.add(
                    UserConfig(
                        user_id=user.id,
                        key=ServiceKeys.IS_OBOTAAI_ENABLED,
                        value=True,
                    )
                )
                session.add_all(
                    [
                        PartnerConfig(
                            partner_id=partner.id,
                            key=PartnerConfigEnum.IS_OBOTAAI_ENABLED.value,
                            value=True,
                            is_active=True,
                        ),
                        PartnerConfig(
                            partner_id=partner.id,
                            key=PartnerConfigEnum.IS_EMAIL_VERIFICATION_ENABLED.value,
                            value=True,
                            is_active=True,
                        ),
                        PartnerConfig(
                            partner_id=partner.id,
                            key=PartnerConfigEnum.IS_WALLET_ENABLED.value,
                            value=True,
                            is_active=True,
                        ),
                        PartnerConfig(
                            partner_id=partner.id,
                            key=PartnerConfigEnum.SUBSCRIPTION_MODE.value,
                            value=SubscriptionModeEnum.SELF_SERVED.value,
                            is_active=True,
                        ),
                    ]
                )
                session.add(
                    UserMetadata(
                        user_id=user.id,
                        meta_key=_meta_key(user.id),
                        meta_value=json.dumps(onboarding_state),
                    )
                )
                await session.commit()
                await session.refresh(partner)
                await session.refresh(user)
            except IntegrityError as exc:
                await session.rollback()
                self.__logger.error(f"Onboarding provisioning conflict for {email}: {exc}")
                raise OnboardingConflictError(AuthExceptionMsg.USER_EXIST) from exc
            except Exception:
                await session.rollback()
                raise

        try:
            await self.__wallet_service.create_wallet(partner.id)
        except WalletAlreadyExistsError:
            pass

        await self.__cache.delete_cache(key)

        access_token = await self._create_session_and_token(request, user)
        self.__logger.info(
            f"Verified email and provisioned partner={partner.id} ({workspace_name}) for user={user.id}"
        )

        return {
            "access_token": access_token,
            "token_type": TokenKeys.TOKEN_TYPE,
            "user": _serialize_user_summary(user),
            "partner": {
                "id": str(partner.id),
                "name": partner.name,
                "slug": None,
            },
            "onboarding": {
                "current_step": onboarding_state["current_step"],
                "status": onboarding_state["status"],
            },
        }

    # ------------------------------------------------------------------
    # State & resume helper: GET /onboarding/state
    # ------------------------------------------------------------------

    async def get_state(self, user_id: UUID) -> dict:
        user, partner, state = await self._load_user_partner_state(user_id)
        if state and state.get("current_step") == OnboardingStep.COMPLETED.value:
            public_state = None
        else:
            public_state = state
        return {
            "user": _serialize_user_summary(user),
            "partner": (
                {
                    "id": str(partner.id),
                    "name": partner.name,
                    "slug": None,
                }
                if partner
                else None
            ),
            "onboarding": public_state,
        }

    # ------------------------------------------------------------------
    # Step 3: /onboarding/profile ("Tell us about you" — Step 1 of 3)
    # ------------------------------------------------------------------

    async def save_profile(
        self, user_id: UUID, payload: OnboardingProfileRequest
    ) -> dict:
        user, _partner, state = await self._load_user_partner_state(user_id)
        state = state or _default_onboarding_state()

        if not payload.skip:
            if payload.country_id or payload.state_id or payload.city_id:
                await self.__location_service.validate_location_hierarchy(
                    payload.country_id,
                    payload.state_id,
                    payload.city_id,
                )

            async with self.__session_factory() as session:
                db_user = await session.get(User, user_id)
                if not db_user:
                    raise OnboardingNotFoundError("User not found.")

                if payload.designation is not None:
                    db_user.designation = payload.designation
                if payload.phone_number is not None:
                    db_user.phone_number = payload.phone_number
                if payload.alternate_phone_number is not None:
                    db_user.alternate_phone_number = payload.alternate_phone_number
                if payload.country_id is not None:
                    db_user.country_id = payload.country_id
                if payload.state_id is not None:
                    db_user.state_id = payload.state_id
                if payload.city_id is not None:
                    db_user.city_id = payload.city_id

                try:
                    await session.commit()
                    await session.refresh(db_user)
                    user = db_user
                except IntegrityError as exc:
                    await session.rollback()
                    raise OnboardingConflictError(
                        AuthExceptionMsg.PHONE_NUMBER_EXIST
                    ) from exc

        state["current_step"] = OnboardingStep.FOCUS.value
        state["status"] = OnboardingStatus.IN_PROGRESS.value
        await self._save_state(user_id, state)

        return {
            "current_step": state["current_step"],
            "status": state["status"],
            "user": _serialize_user_summary(user),
        }

    # ------------------------------------------------------------------
    # Step 4: /onboarding/focus (Step 2 of 3)
    # ------------------------------------------------------------------

    async def save_focus(self, user_id: UUID, payload: OnboardingFocusRequest) -> dict:
        _user, _partner, state = await self._load_user_partner_state(user_id)
        state = state or _default_onboarding_state()
        state["agent_focus"] = payload.agent_focus.value
        state["agent_focus_custom"] = (
            payload.agent_focus_custom
            if payload.agent_focus.value == "something_else"
            else None
        )
        state["current_step"] = OnboardingStep.REFERRAL.value
        state["status"] = OnboardingStatus.IN_PROGRESS.value
        await self._save_state(user_id, state)
        return {
            "current_step": state["current_step"],
            "status": state["status"],
            "agent_focus": state["agent_focus"],
            "agent_focus_custom": state["agent_focus_custom"],
        }

    # ------------------------------------------------------------------
    # Step 5: /onboarding/referral (Step 3 of 3)
    # ------------------------------------------------------------------

    async def save_referral(
        self, user_id: UUID, payload: OnboardingReferralRequest
    ) -> dict:
        _user, partner, state = await self._load_user_partner_state(user_id)
        state = state or _default_onboarding_state()
        if not payload.skip and payload.referral_source is not None:
            state["referral_source"] = payload.referral_source.value
            state["referral_source_other"] = (
                payload.referral_source_other
                if payload.referral_source.value == "other"
                else None
            )
        state["provisioning_steps"] = [dict(s) for s in DEFAULT_PROVISIONING_STEPS]
        state["current_step"] = OnboardingStep.PROVISIONING.value
        state["status"] = OnboardingStatus.PROVISIONING.value
        await self._save_state(user_id, state)
        return {
            "current_step": state["current_step"],
            "status": state["status"],
            "workspace_name": partner.name if partner else None,
            "agent_focus": state.get("agent_focus"),
            "provisioning_steps": state["provisioning_steps"],
        }

    # ------------------------------------------------------------------
    # Step 6: /onboarding/status & /onboarding/retry-provisioning
    # ------------------------------------------------------------------

    async def get_status(self, user_id: UUID) -> dict:
        user, partner, state = await self._load_user_partner_state(user_id)
        state = state or _default_onboarding_state()

        if state.get("current_step") == OnboardingStep.PROVISIONING.value:
            completed_steps = [
                {**s, "status": "completed"}
                for s in (state.get("provisioning_steps") or DEFAULT_PROVISIONING_STEPS)
            ]
            state["provisioning_steps"] = completed_steps
            state["current_step"] = OnboardingStep.READY.value
            state["status"] = OnboardingStatus.READY.value
            await self._save_state(user_id, state)

        return {
            "current_step": state["current_step"],
            "status": state["status"],
            "first_name": _split_first_name(user.name),
            "workspace_name": partner.name if partner else None,
            "agent_focus": state.get("agent_focus"),
            "provisioning_steps": state.get("provisioning_steps") or [],
            "draft_agent_id": state.get("draft_agent_id"),
            "starter_kb_id": state.get("starter_kb_id"),
            "error": None,
        }

    async def retry_provisioning(self, user_id: UUID) -> dict:
        return await self.get_status(user_id)

    # ------------------------------------------------------------------
    # Step 7: /onboarding/complete
    # ------------------------------------------------------------------

    async def complete(
        self, request: Request, user_id: UUID, payload: OnboardingCompleteRequest
    ) -> dict:
        user, _partner, state = await self._load_user_partner_state(user_id)
        state = state or _default_onboarding_state()
        state["entry_action"] = payload.entry_action.value
        state["current_step"] = OnboardingStep.COMPLETED.value
        state["status"] = OnboardingStatus.COMPLETED.value
        await self._save_state(user_id, state)

        async with self.__session_factory() as session:
            db_user = await session.get(User, user_id)
            if db_user:
                db_user.is_walkthrough_completed = (
                    payload.entry_action.value != "start_tour"
                )
                await session.commit()
                await session.refresh(db_user)
                user = db_user

        access_token = await self._create_session_and_token(request, user)
        redirect_to = (
            "/?tour=start" if payload.entry_action.value == "start_tour" else "/"
        )
        return {
            "current_step": OnboardingStep.COMPLETED.value,
            "status": OnboardingStatus.COMPLETED.value,
            "entry_action": payload.entry_action.value,
            "partner_id": str(user.partner_id) if user.partner_id else None,
            "draft_agent_id": state.get("draft_agent_id"),
            "redirect_to": redirect_to,
            "access_token": access_token,
            "token_type": TokenKeys.TOKEN_TYPE,
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _check_signup_conflicts(
        self,
        email: str,
        workspace_name: str,
        phone_number: Optional[str] = None,
        alternate_phone_number: Optional[str] = None,
    ) -> None:
        async with self.__session_factory() as session:
            existing_email = await session.execute(
                select(User.id).where(func.lower(User.email) == email.lower()).limit(1)
            )
            if existing_email.scalar_one_or_none():
                raise OnboardingConflictError(AuthExceptionMsg.EMAIL_EXIST)

            existing_partner = await session.execute(
                select(Partner.id)
                .where(
                    (func.lower(Partner.name) == workspace_name.lower())
                    | (func.lower(Partner.company_legal_name) == workspace_name.lower())
                )
                .limit(1)
            )
            if existing_partner.scalar_one_or_none():
                raise OnboardingConflictError(
                    "A workspace with this name already exists. Please choose another name."
                )

            if phone_number:
                existing_phone = await session.execute(
                    select(User.id).where(User.phone_number == phone_number).limit(1)
                )
                if existing_phone.scalar_one_or_none():
                    raise OnboardingConflictError(AuthExceptionMsg.PHONE_NUMBER_EXIST)

            if alternate_phone_number:
                existing_alt = await session.execute(
                    select(User.id)
                    .where(User.alternate_phone_number == alternate_phone_number)
                    .limit(1)
                )
                if existing_alt.scalar_one_or_none():
                    raise OnboardingConflictError(
                        "User with this alternate phone number already exist"
                    )

    async def _load_user_partner_state(
        self, user_id: UUID
    ) -> tuple[User, Optional[Partner], Optional[dict]]:
        async with self.__session_factory() as session:
            user = await session.get(User, user_id)
            if not user:
                raise OnboardingNotFoundError("User not found.")
            partner = (
                await session.get(Partner, user.partner_id) if user.partner_id else None
            )
            meta_result = await session.execute(
                select(UserMetadata).where(UserMetadata.user_id == user_id).limit(1)
            )
            meta = meta_result.scalar_one_or_none()
            state: Optional[dict] = None
            if meta and meta.meta_value:
                try:
                    parsed = json.loads(meta.meta_value)
                    if isinstance(parsed, dict):
                        state = parsed
                except json.JSONDecodeError:
                    state = None
            return user, partner, state

    async def _save_state(self, user_id: UUID, state: dict) -> None:
        serialized = json.dumps(state)
        async with self.__session_factory() as session:
            meta_result = await session.execute(
                select(UserMetadata).where(UserMetadata.user_id == user_id).limit(1)
            )
            meta = meta_result.scalar_one_or_none()
            if meta:
                meta.meta_value = serialized
            else:
                session.add(
                    UserMetadata(
                        user_id=user_id,
                        meta_key=_meta_key(user_id),
                        meta_value=serialized,
                    )
                )
            await session.commit()

    async def _create_session_and_token(self, request: Request, user: User) -> str:
        expire_minutes = int(ENV.ACCESS_TOKEN_EXPIRE_MINUTES)
        user_session_id = str(uuid.uuid4())
        device_info = request.headers.get("User-Agent", "Unknown")
        ip_address = request.client.host if request.client else "Unknown"
        expiry_time = int(DateTimeUtil.get_current_time() + (expire_minutes * 60 * 1000))

        user_session = await self.__user_session_service.create_user_session(
            {
                "user_id": user.id,
                "session_id": user_session_id,
                "device_info": device_info,
                "ip_address": ip_address,
                "service_name": "obotaai",
                "expiry_time": expiry_time,
            }
        )
        access_token_expires = timedelta(minutes=expire_minutes)
        token_data: Dict[str, Any] = {
            TokenKeys.IS_ACTIVE: user_session.is_active,
            TokenKeys.USER_SESSION_ID: user_session_id,
            TokenKeys.USER_ID: user.id,
            TokenKeys.NAME: user.name,
            TokenKeys.PARTNER: user.partner_id,
            TokenKeys.IS_TALKO_ENABLED: False,
            TokenKeys.IS_INTERNAL: bool(user.is_internal),
            TokenKeys.IS_WALLET_ENABLED: True,
            TokenKeys.IS_OBOTAAI_ENABLED: True,
            TokenKeys.SUBSCRIPTION_MODE: SubscriptionModeEnum.SELF_SERVED.value,
        }
        access_token: str = await self.__auth_utility.create_access_token(
            token_data, expires_delta=access_token_expires
        )
        await self.__cache.set_cache(
            key=CacheKeys.TOKEN.format(user.partner_id, access_token),
            value=json.dumps(token_data, default=str),
            ttl=access_token_expires,
        )
        return access_token
