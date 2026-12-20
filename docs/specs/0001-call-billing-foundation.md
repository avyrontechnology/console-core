# 0001 — Call billing foundation (Obotaai campaigns v2, Phase 0)

Status: implementing. Parent plan: `voiceai/docs/plans/campaigns-v2-plan.md` §8.
Scope: **console-core only** (+ a small console-core-ui follow-up). No talko/voiceai change.

## Problem

1. Calls placed by Obotaai are never charged: nothing prices them and there is no per-partner call rate.
2. The existing per-call debit (`WalletDebit` / `WalletService.debit_call_charge`) is idempotent only for
   *sequential* retries. It does `find(call_id)` outside the wallet row lock and there is no unique
   constraint, so two concurrent debits for one `call_id` can both charge.
3. Callers send a pre-computed `amount`; every product would have to price calls itself.

## Goals

- One pricer: console-core prices a call from the partner's own billing config (Makunai model).
- Race-free idempotency per `(wallet, call_id)`, enforced by the database.
- Rates can only be set by **internal (platform) users** — never by the partner being billed.
- Zero behavioural change for existing Talko / Makunai flows (except: the race fix applies to them too).

## Non-goals

Budget freeze/unfreeze (later `reserve/release`), per-call flat fee, currency conversion, chat/token rates,
voiceai/talko changes, UI beyond the rate form.

## Design

### 1. Billing config — `console_partner_config` key `obotaai_billing_config`

JSON value (strict, `extra=forbid`):

| field | type | rule |
|---|---|---|
| `voice_rate` | decimal, rate per minute | `0 ≤ rate ≤ 1000`, ≤ 4 decimal places |
| `voice_billing_mode` | `MINUTE_BASED` \| `SECOND_BASED` | required |
| `currency` | string | must equal the wallet currency (`INR`) |

- Stored as a `PartnerConfig` row (history of changes kept by `update_history`), **not** added to
  `PartnerConfigEnum`, so the generic `POST /partner-config` and `PATCH /partner-configs/{id}` paths cannot write it.
- Written only through new `PUT /partner-configs/{partner_id}/billing` (permission
  `console:upsert_partner_config` **and** `is_user_internal`). A partner admin editing their own partner gets 401.
  The route does not log users out / unsubscribe notifications (unlike the generic update).
- Read: `GET /partner-configs/{partner_id}` already lists all active rows (read-only to the partner).
- Missing, inactive, or invalid config ⇒ "billing not configured" (never "free").

### 2. `WalletChargeCall` RPC (partner_wallet.proto)

Request: `partner_id`, `service_name` (`obotaai` | `Talko`), `call_id`, `duration_seconds` (double), `description`.
Response: `outcome` (`CHARGED` | `ALREADY_CHARGED` | `NOT_CONNECTED` | `ZERO_AMOUNT`), `transaction_id`, `amount`,
`remaining_balance`, `billed_seconds`, `billed_minutes`.

Pricing (Decimal only, no floats): `MINUTE_BASED` = `ceil(seconds/60) × rate`; `SECOND_BASED` = `seconds × rate / 60`;
round half-up to 0.01. Applied order: validate input → `duration ≤ 0` ⇒ `NOT_CONNECTED` (no transaction, config not required)
→ load config → price → `amount == 0` ⇒ `ZERO_AMOUNT` (no transaction) → idempotent debit.

Errors (gRPC status + stable token at the start of `details`):

| condition | status | token |
|---|---|---|
| bad `partner_id`/`call_id`/`service_name`/`duration` (NaN, inf, negative, > 86 400 s) | INVALID_ARGUMENT | `INVALID_ARGUMENT` |
| wallet missing | NOT_FOUND | `WALLET_NOT_FOUND` |
| config missing/inactive/invalid | FAILED_PRECONDITION | `BILLING_NOT_CONFIGURED` |
| config currency ≠ wallet currency | FAILED_PRECONDITION | `BILLING_CURRENCY_MISMATCH` |
| balance too low (no negative balances, unchanged invariant) | FAILED_PRECONDITION | `INSUFFICIENT_BALANCE` |
| anything else | INTERNAL | `INTERNAL` |

The transaction `attributes` record the audit trail: `call_id`, `billed_seconds`, `billed_minutes`, `voice_rate`,
`voice_billing_mode`, `source="charge_call"`. A retry with a *different* duration returns the original charge
(first write wins) and logs a warning with both values.

### 3. Idempotency — database-enforced

Migration adds a partial unique index on `console_wallet_transactions`:
`(wallet_id, (attributes->>'call_id')) WHERE transaction_type = 'DEBIT' AND attributes->>'call_id' IS NOT NULL`
(`CREATE UNIQUE INDEX CONCURRENTLY`). Before creating it the migration **fails with a report of duplicates**
(never deletes money records). `_debit_once` (shared by `debit_call_charge` and `charge_call`):
fast-path lookup → debit → on that index's `IntegrityError` re-read and return the original (`already_charged`).
Because the index is per wallet + call_id (not per service), a Talko `price_call` and an Obotaai charge of the
*same* call cannot both bill it.

## Edge-case register

| # | Case | Required behaviour | Test |
|---|---|---|---|
| 1 | 50 concurrent identical charges | exactly 1 transaction, balance reduced once, all return same `transaction_id` | real-Postgres integration |
| 2 | sequential replay | `ALREADY_CHARGED`, no second debit | unit |
| 3 | `duration = 0` / negative | `NOT_CONNECTED` / `INVALID_ARGUMENT`; no transaction | unit |
| 4 | `NaN`, `inf`, > 86 400 | `INVALID_ARGUMENT` | unit |
| 5 | rate 0 or amount rounds to 0.00 | `ZERO_AMOUNT`, no transaction | unit |
| 6 | MINUTE_BASED 1 s, 60 s, 61 s | 1, 1, 2 minutes | unit |
| 7 | SECOND_BASED 90 s @ 1.00/min | 1.50; rounding half-up (0.005 → 0.01) | unit |
| 8 | config missing / `is_active=false` / bad JSON / unknown field / negative rate / mode typo | `BILLING_NOT_CONFIGURED`, never silent free | unit |
| 9 | currency mismatch | `BILLING_CURRENCY_MISMATCH` | unit |
| 10 | insufficient balance | `INSUFFICIENT_BALANCE`, wallet unchanged, retry later still works | unit |
| 11 | wallet missing | `WALLET_NOT_FOUND` | unit |
| 12 | retry with different duration | original amount returned, warning logged | unit |
| 13 | rate changes between two different calls | each call priced with the rate at its charge time; used rate stored in attributes | unit |
| 14 | partner admin sets own billing config | 401, nothing written | unit |
| 15 | internal user sets partner config | stored, history entry, no session logout | unit |
| 16 | invalid payload on set | 422 with field errors (request validation), nothing written | unit |
| 17 | Talko `price_call` and Obotaai charge same `call_id` | only one debit | integration |
| 18 | `service_name` unknown | `INVALID_ARGUMENT` (not INTERNAL) | unit |
| 19 | `call_id` empty/whitespace/> 128 chars | `INVALID_ARGUMENT` | unit |
| 20 | migration with pre-existing duplicate `call_id` | migration aborts with a list; nothing deleted | integration |
| 21 | existing `WalletDebit` Talko/Makunai flows | unchanged results (existing tests pass) | existing suite |

## Rollout / rollback

Additive: new RPC, new index, new route, new config key. Deploy order: console-core (index first via migration, then code).
No caller exists until Phase 2, so nothing is charged by this phase. Rollback: redeploy previous image; the index is
harmless and may stay (downgrade drops it).

## Acceptance

All edge-case tests pass; `pytest` for wallet + partner_config green; no existing test modified except where the
shared `_debit_once` refactor requires it; migration verified on a real Postgres (upgrade, duplicate abort, downgrade).
