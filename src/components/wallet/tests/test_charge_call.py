"""WalletService.charge_call + WalletChargeCall RPC (mock-based; the real-database
concurrency proof lives in test_charge_call_integration.py)."""

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from grpc import StatusCode
from grpc_interceptor.exceptions import GrpcException
from sqlalchemy.exc import IntegrityError

from src.components.wallet.billing import CALL_DEBIT_UNIQUE_INDEX
from src.components.wallet.enum import ServiceName
from src.components.wallet.errors import (
    BillingCurrencyMismatchError,
    BillingNotConfiguredError,
    InsufficientBalanceError,
    InvalidChargeInputError,
    WalletNotFoundError,
)
from src.components.wallet.rpc import WalletServiceGRPC
from src.components.wallet.services import WalletService
from src.pub.partner_wallet_pb2 import ChargeOutcome, WalletChargeCallRequest

PARTNER = UUID("11111111-1111-1111-1111-111111111111")
WALLET_ID = UUID("33333333-3333-3333-3333-333333333333")
TXN_ID = UUID("22222222-2222-2222-2222-222222222222")
GOOD = {"voice_rate": "1.00", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"}


def make_service(config=GOOD, wallet_currency="INR"):
    wallet_repo = AsyncMock()
    wallet = MagicMock(id=WALLET_ID, balance=Decimal("100.00"), currency=wallet_currency)
    wallet_repo.get_wallet_by_partner_id.return_value = wallet
    wallet_repo.find_call_debit.return_value = None
    txn = MagicMock(id=TXN_ID, amount=Decimal("2.00"), remaining_balance=Decimal("98.00"), attributes={})
    wallet_repo.debit_call_once.return_value = (MagicMock(balance=Decimal("98.00")), txn, False)
    cfg_repo = AsyncMock()
    cfg_repo.get_active_config_value.return_value = config
    logger = MagicMock()
    return WalletService(wallet_repo, logger, partner_config_repository=cfg_repo), wallet_repo, cfg_repo, logger


async def charge(svc, **kw):
    args = dict(partner_id=PARTNER, service_name=ServiceName.OBOTAAI, call_id="call-1", duration_seconds=61)
    args.update(kw)
    return await svc.charge_call(**args)


@pytest.mark.asyncio
class TestChargeCall:
    async def test_charged_prices_and_records_audit_attributes(self):
        svc, repo, _, _ = make_service()
        result = await charge(svc, duration_seconds=61)  # 2 started minutes @ 1.00
        assert result["outcome"] == "CHARGED"
        assert result["amount"] == 2.0 and result["billed_minutes"] == 2.0 and result["billed_seconds"] == 61.0
        assert result["transaction_id"] == TXN_ID
        kwargs = repo.debit_call_once.await_args.kwargs
        assert kwargs["amount"] == Decimal("2.00")
        assert kwargs["service_name"] == ServiceName.OBOTAAI
        assert kwargs["attributes"] == {
            "call_id": "call-1", "billed_seconds": "61", "billed_minutes": "2",
            "voice_rate": "1.00", "voice_billing_mode": "MINUTE_BASED", "source": "charge_call",
        }

    @pytest.mark.parametrize("seconds", [0, 0.0, -0.0])
    async def test_not_connected_costs_nothing_and_needs_no_config_or_wallet(self, seconds):
        svc, repo, cfg_repo, _ = make_service(config=None)
        repo.get_wallet_by_partner_id.return_value = None
        result = await charge(svc, duration_seconds=seconds)
        assert result["outcome"] == "NOT_CONNECTED" and result["amount"] == 0
        repo.debit_call_once.assert_not_awaited()
        cfg_repo.get_active_config_value.assert_not_awaited()

    @pytest.mark.parametrize("bad", [-1, float("nan"), float("inf"), 86401, "5", None])
    async def test_invalid_duration(self, bad):
        svc, repo, _, _ = make_service()
        with pytest.raises(InvalidChargeInputError):
            await charge(svc, duration_seconds=bad)
        repo.debit_call_once.assert_not_awaited()

    @pytest.mark.parametrize("bad", ["", "  ", "x" * 129, None])
    async def test_invalid_call_id(self, bad):
        svc, repo, _, _ = make_service()
        with pytest.raises(InvalidChargeInputError):
            await charge(svc, call_id=bad)
        repo.debit_call_once.assert_not_awaited()

    async def test_unknown_service_name(self):
        svc, repo, _, _ = make_service()
        with pytest.raises(InvalidChargeInputError):
            await charge(svc, service_name="nope")
        repo.debit_call_once.assert_not_awaited()

    async def test_wallet_missing(self):
        svc, repo, _, _ = make_service()
        repo.get_wallet_by_partner_id.return_value = None
        with pytest.raises(WalletNotFoundError):
            await charge(svc)

    @pytest.mark.parametrize(
        "config",
        [
            None,
            {},
            {"voice_rate": "-1", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"},
            {"voice_rate": "1", "voice_billing_mode": "WEIRD", "currency": "INR"},
            {"voice_rate": "1", "voice_billing_mode": "MINUTE_BASED", "currency": "INR", "typo": 1},
        ],
    )
    async def test_missing_or_invalid_config_is_an_error_never_free(self, config):
        svc, repo, _, _ = make_service(config=config)
        with pytest.raises(BillingNotConfiguredError):
            await charge(svc)
        repo.debit_call_once.assert_not_awaited()

    async def test_no_config_repository_wired_is_not_free(self):
        wallet_repo = AsyncMock()
        wallet_repo.get_wallet_by_partner_id.return_value = MagicMock(id=WALLET_ID, currency="INR")
        wallet_repo.find_call_debit.return_value = None
        svc = WalletService(wallet_repo, MagicMock())
        with pytest.raises(BillingNotConfiguredError):
            await charge(svc)

    async def test_currency_mismatch(self):
        svc, repo, _, _ = make_service(wallet_currency="USD")
        with pytest.raises(BillingCurrencyMismatchError):
            await charge(svc)
        repo.debit_call_once.assert_not_awaited()

    async def test_zero_rate_is_zero_amount_no_transaction(self):
        svc, repo, _, _ = make_service(config={**GOOD, "voice_rate": "0"})
        result = await charge(svc)
        assert result["outcome"] == "ZERO_AMOUNT"
        repo.debit_call_once.assert_not_awaited()

    async def test_amount_rounding_to_zero_is_zero_amount(self):
        svc, repo, _, _ = make_service(
            config={"voice_rate": "0.0049", "voice_billing_mode": "SECOND_BASED", "currency": "INR"}
        )
        result = await charge(svc, duration_seconds=60)
        assert result["outcome"] == "ZERO_AMOUNT"
        repo.debit_call_once.assert_not_awaited()

    async def test_insufficient_balance_propagates_and_nothing_recorded(self):
        svc, repo, _, _ = make_service()
        repo.debit_call_once.side_effect = InsufficientBalanceError("Insufficient available balance.")
        with pytest.raises(InsufficientBalanceError):
            await charge(svc)

    async def test_replay_returns_original_even_if_config_removed(self):
        svc, repo, cfg_repo, logger = make_service(config=None)
        original = MagicMock(
            id=TXN_ID, amount=Decimal("2.00"), remaining_balance=Decimal("98.00"),
            attributes={"billed_seconds": "61", "billed_minutes": "2"},
        )
        repo.find_call_debit.return_value = original
        result = await charge(svc, duration_seconds=61)
        assert result["outcome"] == "ALREADY_CHARGED" and result["amount"] == 2.0
        repo.debit_call_once.assert_not_awaited()
        cfg_repo.get_active_config_value.assert_not_awaited()
        logger.warning.assert_not_called()

    async def test_replay_with_different_duration_keeps_original_and_warns(self):
        svc, repo, _, logger = make_service()
        repo.find_call_debit.return_value = MagicMock(
            id=TXN_ID, amount=Decimal("2.00"), remaining_balance=Decimal("98.00"),
            attributes={"billed_seconds": "61", "billed_minutes": "2"},
        )
        result = await charge(svc, duration_seconds=500)
        assert result["outcome"] == "ALREADY_CHARGED"
        assert result["billed_seconds"] == 61.0 and result["amount"] == 2.0
        logger.warning.assert_called_once()

    async def test_lost_race_inside_repository_returns_original(self):
        svc, repo, _, _ = make_service()
        winner = MagicMock(id=TXN_ID, amount=Decimal("2.00"), remaining_balance=Decimal("98.00"), attributes={})
        repo.debit_call_once.return_value = (MagicMock(), winner, True)
        result = await charge(svc)
        assert result["outcome"] == "ALREADY_CHARGED" and result["transaction_id"] == TXN_ID

    async def test_unique_index_violation_is_recovered_as_already_charged(self):
        svc, repo, _, _ = make_service()
        orig = Exception('duplicate key value violates unique constraint "{}"'.format(CALL_DEBIT_UNIQUE_INDEX))
        repo.debit_call_once.side_effect = IntegrityError("INSERT", {}, orig)
        winner = MagicMock(id=TXN_ID, amount=Decimal("2.00"), remaining_balance=Decimal("98.00"), attributes={})
        repo.find_call_debit.side_effect = [None, winner]  # fast path misses, recovery finds it
        result = await charge(svc)
        assert result["outcome"] == "ALREADY_CHARGED"

    async def test_other_integrity_errors_are_not_swallowed(self):
        svc, repo, _, _ = make_service()
        repo.debit_call_once.side_effect = IntegrityError("INSERT", {}, Exception("some other constraint"))
        with pytest.raises(IntegrityError):
            await charge(svc)

    async def test_rate_is_read_per_charge_not_cached(self):
        svc, repo, cfg_repo, _ = make_service()
        await charge(svc, call_id="a", duration_seconds=60)
        cfg_repo.get_active_config_value.return_value = {**GOOD, "voice_rate": "3"}
        await charge(svc, call_id="b", duration_seconds=60)
        amounts = [c.kwargs["amount"] for c in repo.debit_call_once.await_args_list]
        assert amounts == [Decimal("1.00"), Decimal("3.00")]


@pytest.mark.asyncio
class TestWalletChargeCallRpc:
    def setup_method(self):
        self.rpc = WalletServiceGRPC(logger=MagicMock())
        self.service = AsyncMock()

    def req(self, **kw):
        base = dict(partner_id=str(PARTNER), service_name="obotaai", call_id="c1", duration_seconds=61.0)
        base.update(kw)
        return WalletChargeCallRequest(**base)

    async def call(self, **kw):
        return await self.rpc.WalletChargeCall(self.req(**kw), MagicMock(), wallet_service=self.service)

    async def test_success_mapping(self):
        self.service.charge_call.return_value = {
            "outcome": "CHARGED", "transaction_id": TXN_ID, "amount": 2.0,
            "remaining_balance": 98.0, "billed_seconds": 61.0, "billed_minutes": 2.0,
        }
        resp = await self.call()
        assert resp.outcome == ChargeOutcome.CHARGED and resp.amount == 2.0
        assert resp.transaction_id == str(TXN_ID) and resp.billed_minutes == 2.0
        kwargs = self.service.charge_call.await_args.kwargs
        assert kwargs["service_name"] is ServiceName.OBOTAAI and kwargs["duration_seconds"] == 61.0

    async def test_not_connected_has_empty_transaction_id(self):
        self.service.charge_call.return_value = {
            "outcome": "NOT_CONNECTED", "transaction_id": None, "amount": 0.0,
            "remaining_balance": 0.0, "billed_seconds": 0.0, "billed_minutes": 0.0,
        }
        resp = await self.call(duration_seconds=0)
        assert resp.outcome == ChargeOutcome.NOT_CONNECTED and resp.transaction_id == ""

    @pytest.mark.parametrize(
        "exc,code,token",
        [
            (InvalidChargeInputError("bad"), StatusCode.INVALID_ARGUMENT, "INVALID_ARGUMENT"),
            (WalletNotFoundError(PARTNER), StatusCode.NOT_FOUND, "WALLET_NOT_FOUND"),
            (BillingNotConfiguredError(PARTNER), StatusCode.FAILED_PRECONDITION, "BILLING_NOT_CONFIGURED"),
            (BillingCurrencyMismatchError("USD", "INR"), StatusCode.FAILED_PRECONDITION, "BILLING_CURRENCY_MISMATCH"),
            (InsufficientBalanceError("low"), StatusCode.FAILED_PRECONDITION, "INSUFFICIENT_BALANCE"),
            (RuntimeError("boom"), StatusCode.INTERNAL, "INTERNAL"),
        ],
    )
    async def test_error_mapping_with_stable_tokens(self, exc, code, token):
        self.service.charge_call.side_effect = exc
        with pytest.raises(GrpcException) as info:
            await self.call()
        assert info.value.status_code == code
        assert info.value.details.startswith(token + ":")

    @pytest.mark.parametrize("kw", [{"partner_id": "not-a-uuid"}, {"service_name": "nope"}, {"service_name": ""}])
    async def test_bad_ids_are_invalid_argument_not_internal(self, kw):
        with pytest.raises(GrpcException) as info:
            await self.call(**kw)
        assert info.value.status_code == StatusCode.INVALID_ARGUMENT
        assert info.value.details.startswith("INVALID_ARGUMENT:")
        self.service.charge_call.assert_not_awaited()
