from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Request

from src.components.auth.error import OtpMediumMissing
from src.components.common.errors import ErrorMsg
from src.components.common.response import (
    BadRequestResponse,
    InternalServerErrorResponse,
    NotFoundResponse,
    ResourceConflictResponse,
    SuccessResponse,
    TooManyRequestsResponse,
    UnauthorizedResponse,
)
from src.components.location.errors import (
    CityNotFoundError,
    CountryNotFoundError,
    StateNotFoundError,
)
from src.components.onboarding.schemas import (
    OnboardingCompleteRequest,
    OnboardingFocusRequest,
    OnboardingProfileRequest,
    OnboardingReferralRequest,
    OnboardingResendOtpRequest,
    OnboardingVerifyEmailRequest,
)
from src.components.onboarding.services import (
    OnboardingConflictError,
    OnboardingNotFoundError,
    OnboardingRateLimitError,
    OnboardingService,
)
from src.core.container import Container
from src.core.environment import ENV
from src.exceptions import AuthException
from src.loggers.console_service_logger import ConsoleServiceLogger


def _attach_session_cookie(response, access_token: str):
    max_age_s = int(ENV.ACCESS_TOKEN_EXPIRE_MINUTES) * 60
    response.set_cookie(
        key=ENV.SESSION_COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=ENV.SESSION_COOKIE_SECURE,
        samesite="lax",
        path="/",
        max_age=max_age_s,
    )
    return response


class OnboardingController:
    onboarding_router = APIRouter(prefix="/onboarding")

    @onboarding_router.post("/verify-email")
    @inject
    async def onboarding_verify_email(
        request: Request,
        payload: OnboardingVerifyEmailRequest,
        onboarding_service: OnboardingService = Depends(
            Provide[Container.onboarding_service]
        ),
        console_service_logger: ConsoleServiceLogger = Depends(
            Provide[Container.console_service_logger]
        ),
    ):
        try:
            result = await onboarding_service.verify_email_and_provision(
                request=request,
                work_email=str(payload.work_email),
                otp=payload.otp,
            )
            response = SuccessResponse(result)
            return _attach_session_cookie(response, result["access_token"])
        except OnboardingNotFoundError as exc:
            return NotFoundResponse(str(exc))
        except OnboardingConflictError as exc:
            return ResourceConflictResponse(str(exc))
        except OnboardingRateLimitError as exc:
            return TooManyRequestsResponse(str(exc))
        except AuthException as exc:
            return UnauthorizedResponse(str(exc))
        except Exception as exc:
            console_service_logger.error(
                f"Unexpected error during onboarding email verification: {repr(exc)}"
            )
            return InternalServerErrorResponse(ErrorMsg.INTERNAL_SERVER_ERROR)

    @onboarding_router.post("/resend-otp")
    @inject
    async def onboarding_resend_otp(
        payload: OnboardingResendOtpRequest,
        onboarding_service: OnboardingService = Depends(
            Provide[Container.onboarding_service]
        ),
        console_service_logger: ConsoleServiceLogger = Depends(
            Provide[Container.console_service_logger]
        ),
    ):
        try:
            result = await onboarding_service.resend_otp(str(payload.work_email))
            return SuccessResponse(result)
        except OnboardingNotFoundError as exc:
            return NotFoundResponse(str(exc))
        except OnboardingRateLimitError as exc:
            return TooManyRequestsResponse(str(exc))
        except OtpMediumMissing as exc:
            return BadRequestResponse(str(exc))
        except Exception as exc:
            console_service_logger.error(
                f"Unexpected error during onboarding OTP resend: {repr(exc)}"
            )
            return InternalServerErrorResponse(ErrorMsg.INTERNAL_SERVER_ERROR)

    @onboarding_router.get("/state")
    @inject
    async def onboarding_get_state(
        request: Request,
        onboarding_service: OnboardingService = Depends(
            Provide[Container.onboarding_service]
        ),
        console_service_logger: ConsoleServiceLogger = Depends(
            Provide[Container.console_service_logger]
        ),
    ):
        try:
            user_id = UUID(str(request.state.user["user_id"]))
            result = await onboarding_service.get_state(user_id)
            return SuccessResponse(result)
        except OnboardingNotFoundError as exc:
            return NotFoundResponse(str(exc))
        except Exception as exc:
            console_service_logger.error(
                f"Unexpected error fetching onboarding state: {repr(exc)}"
            )
            return InternalServerErrorResponse(ErrorMsg.INTERNAL_SERVER_ERROR)

    @onboarding_router.post("/profile")
    @inject
    async def onboarding_save_profile(
        request: Request,
        payload: OnboardingProfileRequest,
        onboarding_service: OnboardingService = Depends(
            Provide[Container.onboarding_service]
        ),
        console_service_logger: ConsoleServiceLogger = Depends(
            Provide[Container.console_service_logger]
        ),
    ):
        try:
            user_id = UUID(str(request.state.user["user_id"]))
            result = await onboarding_service.save_profile(user_id, payload)
            return SuccessResponse(result)
        except (CountryNotFoundError, StateNotFoundError, CityNotFoundError) as exc:
            return BadRequestResponse(str(exc))
        except OnboardingConflictError as exc:
            return ResourceConflictResponse(str(exc))
        except OnboardingNotFoundError as exc:
            return NotFoundResponse(str(exc))
        except Exception as exc:
            console_service_logger.error(
                f"Unexpected error saving onboarding profile: {repr(exc)}"
            )
            return InternalServerErrorResponse(ErrorMsg.INTERNAL_SERVER_ERROR)

    @onboarding_router.post("/focus")
    @inject
    async def onboarding_save_focus(
        request: Request,
        payload: OnboardingFocusRequest,
        onboarding_service: OnboardingService = Depends(
            Provide[Container.onboarding_service]
        ),
        console_service_logger: ConsoleServiceLogger = Depends(
            Provide[Container.console_service_logger]
        ),
    ):
        try:
            user_id = UUID(str(request.state.user["user_id"]))
            result = await onboarding_service.save_focus(user_id, payload)
            return SuccessResponse(result)
        except OnboardingNotFoundError as exc:
            return NotFoundResponse(str(exc))
        except Exception as exc:
            console_service_logger.error(
                f"Unexpected error saving onboarding focus: {repr(exc)}"
            )
            return InternalServerErrorResponse(ErrorMsg.INTERNAL_SERVER_ERROR)

    @onboarding_router.post("/referral")
    @inject
    async def onboarding_save_referral(
        request: Request,
        payload: OnboardingReferralRequest,
        onboarding_service: OnboardingService = Depends(
            Provide[Container.onboarding_service]
        ),
        console_service_logger: ConsoleServiceLogger = Depends(
            Provide[Container.console_service_logger]
        ),
    ):
        try:
            user_id = UUID(str(request.state.user["user_id"]))
            result = await onboarding_service.save_referral(user_id, payload)
            return SuccessResponse(result)
        except OnboardingNotFoundError as exc:
            return NotFoundResponse(str(exc))
        except Exception as exc:
            console_service_logger.error(
                f"Unexpected error saving onboarding referral: {repr(exc)}"
            )
            return InternalServerErrorResponse(ErrorMsg.INTERNAL_SERVER_ERROR)

    @onboarding_router.get("/status")
    @inject
    async def onboarding_get_status(
        request: Request,
        onboarding_service: OnboardingService = Depends(
            Provide[Container.onboarding_service]
        ),
        console_service_logger: ConsoleServiceLogger = Depends(
            Provide[Container.console_service_logger]
        ),
    ):
        try:
            user_id = UUID(str(request.state.user["user_id"]))
            result = await onboarding_service.get_status(user_id)
            return SuccessResponse(result)
        except OnboardingNotFoundError as exc:
            return NotFoundResponse(str(exc))
        except Exception as exc:
            console_service_logger.error(
                f"Unexpected error fetching onboarding status: {repr(exc)}"
            )
            return InternalServerErrorResponse(ErrorMsg.INTERNAL_SERVER_ERROR)

    @onboarding_router.post("/retry-provisioning")
    @inject
    async def onboarding_retry_provisioning(
        request: Request,
        onboarding_service: OnboardingService = Depends(
            Provide[Container.onboarding_service]
        ),
        console_service_logger: ConsoleServiceLogger = Depends(
            Provide[Container.console_service_logger]
        ),
    ):
        try:
            user_id = UUID(str(request.state.user["user_id"]))
            result = await onboarding_service.retry_provisioning(user_id)
            return SuccessResponse(result)
        except OnboardingNotFoundError as exc:
            return NotFoundResponse(str(exc))
        except Exception as exc:
            console_service_logger.error(
                f"Unexpected error retrying onboarding provisioning: {repr(exc)}"
            )
            return InternalServerErrorResponse(ErrorMsg.INTERNAL_SERVER_ERROR)

    @onboarding_router.post("/complete")
    @inject
    async def onboarding_complete(
        request: Request,
        payload: OnboardingCompleteRequest,
        onboarding_service: OnboardingService = Depends(
            Provide[Container.onboarding_service]
        ),
        console_service_logger: ConsoleServiceLogger = Depends(
            Provide[Container.console_service_logger]
        ),
    ):
        try:
            user_id = UUID(str(request.state.user["user_id"]))
            result = await onboarding_service.complete(request, user_id, payload)
            response = SuccessResponse(result)
            if result.get("access_token"):
                _attach_session_cookie(response, result["access_token"])
            return response
        except OnboardingNotFoundError as exc:
            return NotFoundResponse(str(exc))
        except Exception as exc:
            console_service_logger.error(
                f"Unexpected error completing onboarding: {repr(exc)}"
            )
            return InternalServerErrorResponse(ErrorMsg.INTERNAL_SERVER_ERROR)
