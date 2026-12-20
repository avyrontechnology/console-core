"""wallet_call_debit_unique_index

One DEBIT per (wallet, call_id): a database-level guarantee that a call is never
charged twice, even by two concurrent requests or by two different products.

Safety:
- Refuses to run (and changes nothing) if duplicate call debits already exist; it
  prints them so a human can reconcile. Money records are NEVER deleted here.
- Built CONCURRENTLY (no long write lock on the transactions table); any INVALID
  leftover from an earlier failed build is dropped first, because
  ``CREATE ... IF NOT EXISTS`` would silently skip it.

Revision ID: c4b7e1a90d35
Revises: 2f79567dd3f2
Create Date: 2026-12-20 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c4b7e1a90d35'
down_revision: Union[str, None] = '2f79567dd3f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "uq_console_wallet_txn_debit_call_id"

_DUPLICATES_SQL = """
SELECT wallet_id::text AS wallet_id,
       attributes ->> 'call_id' AS call_id,
       count(*) AS n,
       array_agg(id::text ORDER BY created_at) AS transaction_ids
FROM console_wallet_transactions
WHERE transaction_type = 'DEBIT'
  AND (attributes ->> 'call_id') IS NOT NULL
GROUP BY wallet_id, attributes ->> 'call_id'
HAVING count(*) > 1
ORDER BY n DESC
LIMIT 50
"""


def upgrade() -> None:
    bind = op.get_bind()
    duplicates = bind.execute(sa.text(_DUPLICATES_SQL)).fetchall()
    if duplicates:
        lines = [
            "wallet={} call_id={} count={} transactions={}".format(
                row.wallet_id, row.call_id, row.n, list(row.transaction_ids)
            )
            for row in duplicates
        ]
        raise RuntimeError(
            "Cannot create {}: {} duplicate (wallet, call_id) DEBIT group(s) exist "
            "(showing up to 50). Reconcile them manually (nothing was changed):\n{}".format(
                INDEX_NAME, len(duplicates), "\n".join(lines)
            )
        )

    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS {}".format(INDEX_NAME))
        op.execute(
            "CREATE UNIQUE INDEX CONCURRENTLY {} "
            "ON console_wallet_transactions (wallet_id, (attributes ->> 'call_id')) "
            "WHERE transaction_type = 'DEBIT' AND (attributes ->> 'call_id') IS NOT NULL".format(
                INDEX_NAME
            )
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS {}".format(INDEX_NAME))
