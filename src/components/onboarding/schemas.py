import re
from typing import List, Optional
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from src.components.onboarding.constants import (
    AgentFocus,
    EntryAction,
    OnboardingStatus,
    OnboardingStep,
    ReferralSource,
)

_PHONE_PATTERN = r"^\+[1-9]\d{7,14}$"


def _empty_to_none(value):
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return value


class OnboardingVerifyEmailRequest(BaseModel):
    work_email: EmailStr
    otp: str = Field(..., pattern=r"^\d{6}$")

    @field_validator("work_email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        if isinstance(value, str):
            return value.strip().lower()
        return value


class OnboardingResendOtpRequest(BaseModel):
    work_email: EmailStr

    @field_validator("work_email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        if isinstance(value, str):
            return value.strip().lower()
        return value


class OnboardingProfileRequest(BaseModel):
    skip: bool = False
    designation: Optional[str] = Field(default=None, max_length=128)
    phone_number: Optional[str] = None
    alternate_phone_number: Optional[str] = None
    country_id: Optional[UUID] = None
    state_id: Optional[UUID] = None
    city_id: Optional[UUID] = None

    @field_validator(
        "designation",
        "phone_number",
        "alternate_phone_number",
        "country_id",
        "state_id",
        "city_id",
        mode="before",
    )
    @classmethod
    def normalize_empty(cls, value):
        return _empty_to_none(value)

    @field_validator("phone_number", "alternate_phone_number")
    @classmethod
    def validate_phone(cls, value):
        if value is None:
            return value
        value = value.removeprefix("tel:")
        if not re.match(_PHONE_PATTERN, value):
            raise ValueError("Enter a valid phone number (e.g., +919988776655).")
        return value


class OnboardingFocusRequest(BaseModel):
    agent_focus: AgentFocus
    agent_focus_custom: Optional[str] = Field(default=None, max_length=500)

    @field_validator("agent_focus_custom", mode="before")
    @classmethod
    def normalize_custom(cls, value):
        return _empty_to_none(value)

    @model_validator(mode="after")
    def require_custom_when_other(self) -> "OnboardingFocusRequest":
        if self.agent_focus == AgentFocus.SOMETHING_ELSE and not self.agent_focus_custom:
            raise ValueError("Tell us briefly what your agents will help with")
        return self


class OnboardingReferralRequest(BaseModel):
    skip: bool = False
    referral_source: Optional[ReferralSource] = None
    referral_source_other: Optional[str] = Field(default=None, max_length=200)

    @field_validator("referral_source_other", mode="before")
    @classmethod
    def normalize_other(cls, value):
        return _empty_to_none(value)

    @model_validator(mode="after")
    def validate_source(self) -> "OnboardingReferralRequest":
        if not self.skip and self.referral_source is None:
            raise ValueError("Pick a referral source or skip this step")
        return self


class OnboardingCompleteRequest(BaseModel):
    entry_action: EntryAction


class ProvisioningStepSchema(BaseModel):
    key: str
    label: str
    status: str


class OnboardingSignupResponse(BaseModel):
    email: EmailStr
    workspace_name: str
    otp_expires_in_seconds: int
    resend_cooldown_seconds: int
    current_step: OnboardingStep = OnboardingStep.VERIFY_EMAIL


class OnboardingResendOtpResponse(BaseModel):
    email: EmailStr
    otp_expires_in_seconds: int
    resend_cooldown_seconds: int
    resend_count: int


class OnboardingStateData(BaseModel):
    current_step: OnboardingStep
    status: OnboardingStatus
    agent_focus: Optional[AgentFocus] = None
    agent_focus_custom: Optional[str] = None
    referral_source: Optional[ReferralSource] = None
    referral_source_other: Optional[str] = None
    provisioning_steps: List[ProvisioningStepSchema] = Field(default_factory=list)
    draft_agent_id: Optional[str] = None
    starter_kb_id: Optional[str] = None
    entry_action: Optional[EntryAction] = None
