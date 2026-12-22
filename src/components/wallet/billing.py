"""Call billing: partner billing config + pure pricing (no I/O).

Mirrors the legacy model (a per-partner rate config, minute- or second-based, a call
that never connected is never billed) but lives in console-core so every product
shares one pricer. All money math uses ``Decimal`` — never floats.
"""

import math
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Any, Mapping, Optional

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

# partner_config key that holds the JSON config (deliberately NOT in PartnerConfigEnum,
# so the generic partner-config create/update paths cannot write it).
OBOTAAI_BILLING_CONFIG_KEY: str = "obotaai_billing_config"

MAX_VOICE_RATE_PER_MINUTE: Decimal = Decimal("1000")
MAX_RATE_DECIMAL_PLACES: int = 4
# A single call longer than 24 h is a bug upstream, not a bill.
MAX_CALL_SECONDS: Decimal = Decimal("86400")
MAX_CALL_ID_LENGTH: int = 128
AMOUNT_QUANTUM: Decimal = Decimal("0.01")
SECONDS_PER_MINUTE: Decimal = Decimal("60")
# Name of the partial unique index created by the migration (see alembic).
CALL_DEBIT_UNIQUE_INDEX: str = "uq_console_wallet_txn_debit_call_id"


class VoiceBillingMode(str, Enum):
    MINUTE_BASED = "MINUTE_BASED"
    SECOND_BASED = "SECOND_BASED"


class CallBillingConfig(BaseModel):
    """Validated shape of ``obotaai_billing_config``. Unknown fields are rejected
    so a typo can never silently turn into a different (or zero) rate."""

    model_config = ConfigDict(extra="forbid", use_enum_values=False)

    voice_rate: Decimal
    voice_billing_mode: VoiceBillingMode
    currency: str

    @field_validator("voice_rate", mode="before")
    @classmethod
    def _reject_bool_and_float_noise(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("voice_rate must be a number")
        # str(float) keeps the shortest repr (1.1 -> "1.1"), avoiding binary noise.
        if isinstance(value, float):
            return str(value)
        return value

    @field_validator("voice_rate")
    @classmethod
    def _rate_in_bounds(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("voice_rate must be finite")
        if value < 0 or value > MAX_VOICE_RATE_PER_MINUTE:
            raise ValueError(
                "voice_rate must be between 0 and {}".format(MAX_VOICE_RATE_PER_MINUTE)
            )
        exponent = value.as_tuple().exponent
        if isinstance(exponent, int) and -exponent > MAX_RATE_DECIMAL_PLACES:
            raise ValueError(
                "voice_rate allows at most {} decimal places".format(
                    MAX_RATE_DECIMAL_PLACES
                )
            )
        return value

    @field_validator("currency")
    @classmethod
    def _currency_shape(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned or len(cleaned) > 6 or not cleaned.isalpha():
            raise ValueError("currency must be 1-6 letters")
        return cleaned

    def to_storage(self) -> dict:
        """JSON-safe form for the partner_config JSON column (rate as string: exact)."""
        return {
            "voice_rate": format(self.voice_rate, "f"),
            "voice_billing_mode": self.voice_billing_mode.value,
            "currency": self.currency,
        }


def parse_billing_config(raw: Optional[Mapping[str, Any]]) -> Optional[CallBillingConfig]:
    """Return the config, or ``None`` when absent/invalid (caller treats None as
    'billing not configured' — never as free)."""
    if not raw or not isinstance(raw, Mapping):
        return None
    try:
        return CallBillingConfig.model_validate(dict(raw))
    except ValidationError:
        return None


def normalize_duration(duration_seconds: Any) -> Decimal:
    """Validate a duration. Raises ``ValueError`` on NaN/inf/negative/too long/non-numeric."""
    if isinstance(duration_seconds, bool) or not isinstance(
        duration_seconds, (int, float, Decimal)
    ):
        raise ValueError("duration_seconds must be a number")
    if isinstance(duration_seconds, float) and not math.isfinite(duration_seconds):
        raise ValueError("duration_seconds must be finite")
    seconds = Decimal(str(duration_seconds))
    if not seconds.is_finite():
        raise ValueError("duration_seconds must be finite")
    if seconds < 0:
        raise ValueError("duration_seconds must not be negative")
    if seconds > MAX_CALL_SECONDS:
        raise ValueError("duration_seconds exceeds {}".format(MAX_CALL_SECONDS))
    return seconds


def validate_call_id(call_id: Any) -> str:
    """Return the trimmed call id or raise ``ValueError``."""
    if not isinstance(call_id, str):
        raise ValueError("call_id must be a string")
    cleaned = call_id.strip()
    if not cleaned:
        raise ValueError("call_id must not be empty")
    if len(cleaned) > MAX_CALL_ID_LENGTH:
        raise ValueError("call_id is longer than {}".format(MAX_CALL_ID_LENGTH))
    if not cleaned.isprintable():
        raise ValueError("call_id contains non-printable characters")
    return cleaned


def billed_minutes(seconds: Decimal) -> Decimal:
    """Whole minutes, rounded up (a started minute is billed)."""
    if seconds <= 0:
        return Decimal(0)
    return (seconds / SECONDS_PER_MINUTE).to_integral_value(rounding=ROUND_CEILING)


def price_call(config: CallBillingConfig, seconds: Decimal) -> Decimal:
    """Amount for a connected duration. ``seconds <= 0`` is never billed."""
    if seconds <= 0:
        return Decimal("0.00")
    if config.voice_billing_mode is VoiceBillingMode.MINUTE_BASED:
        amount = billed_minutes(seconds) * config.voice_rate
    else:
        amount = seconds * config.voice_rate / SECONDS_PER_MINUTE
    return amount.quantize(AMOUNT_QUANTUM, rounding=ROUND_HALF_UP)
