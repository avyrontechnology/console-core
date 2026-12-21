from enum import Enum


class OnboardingStep(str, Enum):
    VERIFY_EMAIL = "verify_email"
    PROFILE = "profile"
    FOCUS = "focus"
    REFERRAL = "referral"
    PROVISIONING = "provisioning"
    READY = "ready"
    COMPLETED = "completed"


class OnboardingStatus(str, Enum):
    IN_PROGRESS = "in_progress"
    PROVISIONING = "provisioning"
    READY = "ready"
    FAILED = "failed"
    COMPLETED = "completed"


class AgentFocus(str, Enum):
    CUSTOMER_SUPPORT = "customer_support"
    SALES = "sales"
    OPERATIONS = "operations"
    MARKETING = "marketing"
    RESEARCH = "research"
    SOMETHING_ELSE = "something_else"


class ReferralSource(str, Enum):
    LINKEDIN = "linkedin"
    FRIEND_OR_COLLEAGUE = "friend_or_colleague"
    GOOGLE_SEARCH = "google_search"
    YOUTUBE = "youtube"
    NEWSLETTER_OR_BLOG = "newsletter_or_blog"
    EVENT_OR_MEETUP = "event_or_meetup"
    OTHER = "other"


class EntryAction(str, Enum):
    OPEN_DRAFT = "open_draft"
    START_TOUR = "start_tour"
    SKIP_TO_DASHBOARD = "skip_to_dashboard"


class OnboardingConfig:
    OTP_LENGTH: int = 6
    OTP_TTL_SECONDS: int = 900  # 15 minutes
    RESEND_COOLDOWN_SECONDS: int = 60
    MAX_OTP_ATTEMPTS: int = 5
    MAX_RESEND_COUNT: int = 5
    PENDING_KEY_PREFIX: str = "onboarding:pending:"
    METADATA_KEY_PREFIX: str = "onboarding:"


DEFAULT_PROVISIONING_STEPS = [
    {"key": "workspace", "label": "Creating your workspace", "status": "completed"},
    {"key": "billing", "label": "Setting up workspace wallet", "status": "completed"},
    {"key": "preferences", "label": "Saving your preferences", "status": "in_progress"},
    {"key": "dashboard", "label": "Preparing your console", "status": "pending"},
]
