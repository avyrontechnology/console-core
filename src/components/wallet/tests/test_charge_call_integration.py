"""Real-PostgreSQL proof of the call-billing guarantees (concurrency, unique index).

Skipped unless ``CONSOLE_TEST_PG_URL`` points at a database already migrated to head
(``alembic upgrade head``), e.g.::

    CONSOLE_TEST_PG_URL=postgresql+asyncpg://postgres@127.0.0.1:5432/consoletest \\
        pytest src/components/wallet/tests/test_charge_call_integration.py

Each test creates its own partner + wallet, so runs do not interfere.
"""

import asyncio
import os
import time
from collections import Counter
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.components.partner_config.repositories import PartnerConfigRepository
from src.components.wallet.billing import OBOTAAI_BILLING_CONFIG_KEY
from src.components.wallet.enum import ServiceName
from src.components.wallet.errors import InsufficientBalanceError
from src.components.wallet.repository import WalletRepository
from src.components.wallet.services import WalletService

PG_URL = os.environ.get("CONSOLE_TEST_PG_URL")
pytestmark = [
    pytest.mark.skipif(not PG_URL, reason="CONSOLE_TEST_PG_URL not set"),
    pytest.mark.asyncio,
]

ACTOR = UUID("44444444-4444-4444-4444-444444444444")
RATE = {"voice_rate": "1.00", "voice_billing_mode": "MINUTE_BASED", "currency": "INR"}


@pytest_asyncio.fixture
async def env():
    engine = create_async_engine(PG_URL, pool_size=30, max_overflow=60)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    logger = MagicMock()
    wallet_repo = WalletRepository(maker, logger)
    cfg_repo = PartnerConfigRepository(maker, logger)
    service = WalletService(wallet_repo, logger, partner_config_repository=cfg_repo)

    async def new_partner(balance="1000.00", config=RATE):
        partner_id, wallet_id = uuid4(), uuid4()
        now = int(time.time())
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO console_partners (id, name, company_legal_name, partner_status, created_at) "
                    "VALUES (:id, :n, :n, 'ACTIVE', :t)"
                ),
                {"id": partner_id, "n": "it-" + str(partner_id)[:8], "t": now},
            )
            await conn.execute(
                text(
                    "INSERT INTO console_wallets (id, partner_id, balance, frozen_balance, currency, created_at) "
                    "VALUES (:id, :p, :b, 0, 'INR', :t)"
                ),
                {"id": wallet_id, "p": partner_id, "b": Decimal(balance), "t": now},
            )
        if config is not None:
            await cfg_repo.upsert_config_value(partner_id, OBOTAAI_BILLING_CONFIG_KEY, config, ACTOR)
        return partner_id, wallet_id

    async def balance(partner_id):
        async with engine.connect() as conn:
            return (
                await conn.execute(text("SELECT balance FROM console_wallets WHERE partner_id=:p"), {"p": partner_id})
            ).scalar_one()

    async def debit_rows(wallet_id, call_id=None):
        sql = "SELECT id FROM console_wallet_transactions WHERE wallet_id=:w AND transaction_type='DEBIT'"
        params = {"w": wallet_id}
        if call_id:
            sql += " AND attributes->>'call_id' = :c"
            params["c"] = call_id
        async with engine.connect() as conn:
            return [r[0] for r in (await conn.execute(text(sql), params)).all()]

    yield SimpleEnv(engine, service, wallet_repo, cfg_repo, new_partner, balance, debit_rows)
    await engine.dispose()


class SimpleEnv:
    def __init__(self, engine, service, wallet_repo, cfg_repo, new_partner, balance, debit_rows):
        self.engine, self.service, self.wallet_repo, self.cfg_repo = engine, service, wallet_repo, cfg_repo
        self.new_partner, self.balance, self.debit_rows = new_partner, balance, debit_rows

    def charge(self, partner_id, call_id, seconds=61, service=ServiceName.OBOTAAI):
        return self.service.charge_call(
            partner_id=partner_id, service_name=service, call_id=call_id, duration_seconds=seconds
        )


async def test_50_concurrent_identical_charges_debit_exactly_once(env):
    partner, wallet = await env.new_partner()
    results = await asyncio.gather(*[env.charge(partner, "call-x") for _ in range(50)])
    assert Counter(r["outcome"] for r in results) == {"CHARGED": 1, "ALREADY_CHARGED": 49}
    assert len({r["transaction_id"] for r in results}) == 1
    assert len(await env.debit_rows(wallet, "call-x")) == 1
    assert await env.balance(partner) == Decimal("998.00")  # 61 s -> 2 min @ 1.00, once


async def test_50_concurrent_distinct_calls_all_charged(env):
    partner, wallet = await env.new_partner()
    results = await asyncio.gather(*[env.charge(partner, "call-{}".format(i), 60) for i in range(50)])
    assert all(r["outcome"] == "CHARGED" for r in results)
    assert len(await env.debit_rows(wallet)) == 50
    assert await env.balance(partner) == Decimal("950.00")


async def test_legacy_debit_path_is_race_free_too(env):
    """The old Talko/Makunai ``debit_call_charge`` used to find-then-debit outside the lock."""
    partner, wallet = await env.new_partner(config=None)
    results = await asyncio.gather(
        *[
            env.service.debit_call_charge(
                partner_id=partner, amount=2.5, currency="INR", call_id="legacy-1", billed_minutes=3
            )
            for _ in range(20)
        ]
    )
    assert sum(1 for r in results if not r["already_charged"]) == 1
    assert len(await env.debit_rows(wallet, "legacy-1")) == 1
    assert await env.balance(partner) == Decimal("997.50")


async def test_same_call_cannot_be_billed_by_two_paths(env):
    partner, wallet = await env.new_partner()
    legacy = await env.service.debit_call_charge(
        partner_id=partner, amount=9.0, currency="INR", call_id="shared-1", billed_minutes=9,
        service_name=ServiceName.TALKO,
    )
    assert legacy["already_charged"] is False
    result = await env.charge(partner, "shared-1")
    assert result["outcome"] == "ALREADY_CHARGED"
    assert len(await env.debit_rows(wallet, "shared-1")) == 1
    assert await env.balance(partner) == Decimal("991.00")


async def test_insufficient_balance_leaves_wallet_untouched_and_retry_works_after_topup(env):
    partner, wallet = await env.new_partner(balance="1.00")
    with pytest.raises(InsufficientBalanceError):
        await env.charge(partner, "poor-1", 61)  # needs 2.00
    assert await env.balance(partner) == Decimal("1.00")
    assert await env.debit_rows(wallet, "poor-1") == []
    async with env.engine.begin() as conn:
        await conn.execute(text("UPDATE console_wallets SET balance = 50 WHERE partner_id=:p"), {"p": partner})
    result = await env.charge(partner, "poor-1", 61)
    assert result["outcome"] == "CHARGED" and await env.balance(partner) == Decimal("48.00")


async def test_transaction_id_is_the_real_transaction_and_audit_attributes_are_stored(env):
    partner, wallet = await env.new_partner()
    result = await env.charge(partner, "audit-1", 125)
    async with env.engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT id, amount, attributes, service_name FROM console_wallet_transactions WHERE wallet_id=:w"),
                {"w": wallet},
            )
        ).one()
    assert row.id == result["transaction_id"] and row.id != wallet  # not the wallet id
    assert row.amount == Decimal("3.00")  # 125 s -> 3 min
    assert row.attributes["billed_seconds"] == "125" and row.attributes["voice_rate"] == "1.00"
    assert row.service_name == "OBOTAAI" or str(row.service_name).lower() == "obotaai"


async def test_rate_change_applies_to_next_call_only(env):
    partner, wallet = await env.new_partner()
    first = await env.charge(partner, "r1", 60)
    await env.cfg_repo.upsert_config_value(partner, OBOTAAI_BILLING_CONFIG_KEY, {**RATE, "voice_rate": "3.00"}, ACTOR)
    second = await env.charge(partner, "r2", 60)
    assert (first["amount"], second["amount"]) == (1.0, 3.0)
    replay = await env.charge(partner, "r1", 60)
    assert replay["outcome"] == "ALREADY_CHARGED" and replay["amount"] == 1.0  # old rate kept


async def test_config_history_is_kept_and_inactive_config_means_not_configured(env):
    partner, _ = await env.new_partner()
    row = await env.cfg_repo.upsert_config_value(partner, OBOTAAI_BILLING_CONFIG_KEY, {**RATE, "voice_rate": "2"}, ACTOR)
    assert row.history and row.history[-1]["previous_value"] == RATE
    async with env.engine.begin() as conn:
        await conn.execute(
            text("UPDATE console_partner_config SET is_active=false WHERE partner_id=:p"), {"p": partner}
        )
    assert await env.cfg_repo.get_active_config_value(partner, OBOTAAI_BILLING_CONFIG_KEY) is None
    from src.components.wallet.errors import BillingNotConfiguredError

    with pytest.raises(BillingNotConfiguredError):
        await env.charge(partner, "inactive-1")


async def test_concurrent_first_config_insert_does_not_error(env):
    partner, _ = await env.new_partner(config=None)
    rows = await asyncio.gather(
        *[env.cfg_repo.upsert_config_value(partner, OBOTAAI_BILLING_CONFIG_KEY, RATE, ACTOR) for _ in range(10)]
    )
    assert len(rows) == 10
    async with env.engine.connect() as conn:
        n = (
            await conn.execute(
                text("SELECT count(*) FROM console_partner_config WHERE partner_id=:p AND key=:k"),
                {"p": partner, "k": OBOTAAI_BILLING_CONFIG_KEY},
            )
        ).scalar_one()
    assert n == 1


async def test_database_index_rejects_duplicate_debits_but_allows_credit_refund(env):
    partner, wallet = await env.new_partner()
    await env.charge(partner, "idx-1", 60)
    insert = (
        "INSERT INTO console_wallet_transactions (id, wallet_id, transaction_type, service_name, amount, "
        "remaining_balance, previous_balance, attributes, created_at) "
        "VALUES (gen_random_uuid(), :w, '{t}', 'OBOTAAI', 1, 1, 1, '{{\"call_id\": \"idx-1\"}}', 1)"
    )
    with pytest.raises(IntegrityError):
        async with env.engine.begin() as conn:
            await conn.execute(text(insert.format(t="DEBIT")), {"w": wallet})
    async with env.engine.begin() as conn:  # a refund (CREDIT) with the same call_id is legitimate
        await conn.execute(text(insert.format(t="CREDIT")), {"w": wallet})
