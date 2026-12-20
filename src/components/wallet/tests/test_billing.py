"""Pure pricing / validation tests for call billing (no I/O)."""

from decimal import Decimal

import pytest

from src.components.wallet.billing import (
    CallBillingConfig,
    VoiceBillingMode,
    billed_minutes,
    normalize_duration,
    parse_billing_config,
    price_call,
    validate_call_id,
)


def cfg(rate="1.00", mode="MINUTE_BASED", currency="INR") -> CallBillingConfig:
    return CallBillingConfig.model_validate(
        {"voice_rate": rate, "voice_billing_mode": mode, "currency": currency}
    )


class TestPricing:
    @pytest.mark.parametrize(
        "seconds,minutes",
        [("0.001", 1), ("1", 1), ("59.9", 1), ("60", 1), ("60.01", 2), ("61", 2), ("120", 2), ("3601", 61)],
    )
    def test_minute_based_rounds_up(self, seconds, minutes):
        assert billed_minutes(Decimal(seconds)) == minutes
        assert price_call(cfg("1.00"), Decimal(seconds)) == Decimal(minutes).quantize(Decimal("0.01"))

    def test_zero_seconds_is_never_billed_either_mode(self):
        for mode in ("MINUTE_BASED", "SECOND_BASED"):
            assert price_call(cfg("5", mode), Decimal("0")) == Decimal("0.00")

    def test_second_based_is_proportional(self):
        assert price_call(cfg("1", "SECOND_BASED"), Decimal("90")) == Decimal("1.50")
        assert price_call(cfg("2.4", "SECOND_BASED"), Decimal("45")) == Decimal("1.80")

    def test_half_up_rounding(self):
        # 30 s @ 0.01/min = 0.005 -> 0.01 (half up, not banker's)
        assert price_call(cfg("0.01", "SECOND_BASED"), Decimal("30")) == Decimal("0.01")
        # 0.0049 rounds to 0.00
        assert price_call(cfg("0.0049", "SECOND_BASED"), Decimal("60")) == Decimal("0.00")

    def test_no_float_noise(self):
        # 181 s -> 4 started minutes; 1.1 (a float input) x 4 must be exactly 4.40
        assert price_call(cfg(1.1), Decimal("181")) == Decimal("4.40")
        assert price_call(cfg(0.1), Decimal("180")) == Decimal("0.30")

    def test_large_call_precise(self):
        assert price_call(cfg("0.35", "SECOND_BASED"), Decimal("86400")) == Decimal("504.00")


class TestConfigValidation:
    @pytest.mark.parametrize(
        "raw",
        [
            None,
            {},
            "string",
            {"voice_rate": "1", "voice_billing_mode": "MINUTE_BASED"},  # no currency
            {"voice_rate": "-1", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"},
            {"voice_rate": "1001", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"},
            {"voice_rate": "1.00001", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"},
            {"voice_rate": "abc", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"},
            {"voice_rate": "NaN", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"},
            {"voice_rate": "Infinity", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"},
            {"voice_rate": True, "voice_billing_mode": "MINUTE_BASED", "currency": "INR"},
            {"voice_rate": "1", "voice_billing_mode": "minute_based", "currency": "INR"},
            {"voice_rate": "1", "voice_billing_mode": "PER_CALL", "currency": "INR"},
            {"voice_rate": "1", "voice_billing_mode": "MINUTE_BASED", "currency": ""},
            {"voice_rate": "1", "voice_billing_mode": "MINUTE_BASED", "currency": "RUPEES-123"},
            # typo'd field must be rejected, never ignored (would silently change the rate)
            {"voice_rate": "1", "voice_billing_mode": "MINUTE_BASED", "currency": "INR", "voice_rates": "9"},
        ],
    )
    def test_invalid_is_none_not_free(self, raw):
        assert parse_billing_config(raw) is None

    def test_valid_roundtrip_and_normalisation(self):
        config = parse_billing_config(
            {"voice_rate": 2.5, "voice_billing_mode": "SECOND_BASED", "currency": " inr "}
        )
        assert config is not None
        assert config.currency == "INR"
        assert config.voice_billing_mode is VoiceBillingMode.SECOND_BASED
        assert config.to_storage() == {
            "voice_rate": "2.5",
            "voice_billing_mode": "SECOND_BASED",
            "currency": "INR",
        }
        # what we store must parse back to the same config
        assert parse_billing_config(config.to_storage()) == config

    def test_zero_rate_is_valid(self):
        config = parse_billing_config(
            {"voice_rate": "0", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"}
        )
        assert config is not None and price_call(config, Decimal("100")) == Decimal("0.00")

    def test_max_boundary(self):
        assert parse_billing_config(
            {"voice_rate": "1000", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"}
        )


class TestInputValidation:
    @pytest.mark.parametrize("value", [0, 0.0, 1, 61.5, 86400, Decimal("12.5")])
    def test_duration_ok(self, value):
        assert normalize_duration(value) >= 0

    @pytest.mark.parametrize(
        "value", [-1, -0.001, float("nan"), float("inf"), float("-inf"), 86400.01, "10", None, True]
    )
    def test_duration_rejected(self, value):
        with pytest.raises(ValueError):
            normalize_duration(value)

    def test_call_id_trimmed(self):
        assert validate_call_id("  abc-123 ") == "abc-123"

    @pytest.mark.parametrize("value", ["", "   ", "x" * 129, "bad\x00id", "new\nline", None, 123])
    def test_call_id_rejected(self, value):
        with pytest.raises(ValueError):
            validate_call_id(value)
