"""api_key_hash_columns

Spec 0090 phase 1: add hash-only verification columns to console_api_keys and
backfill them from the existing keys. Purely additive: the plaintext ``key``
column and every existing lookup keep working unchanged.

Revision ID: d8e2f5b71a06
Revises: c4b7e1a90d35
Create Date: 2026-12-21 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'd8e2f5b71a06'
down_revision: Union[str, None] = 'c4b7e1a90d35'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "console_api_keys"
INDEX = "ix_console_api_keys_key_hash"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("key_hash", sa.String(64), nullable=True))
    op.add_column(TABLE, sa.Column("key_prefix", sa.String(16), nullable=True))
    op.add_column(TABLE, sa.Column("audiences", sa.JSON(), nullable=True))
    op.add_column(TABLE, sa.Column("last_used_at", sa.BigInteger(), nullable=True))
    op.add_column(TABLE, sa.Column("revoked_at", sa.BigInteger(), nullable=True))
    op.add_column(
        TABLE,
        sa.Column("source", sa.String(16), nullable=False, server_default="console"),
    )
    # Backfill from the existing plaintext keys (SHA-256 hex, same as Talko's partner keys).
    op.execute(
        f"UPDATE {TABLE} SET key_hash = encode(sha256(convert_to(key, 'UTF8')), 'hex'), "
        f"key_prefix = left(key, 8) WHERE key_hash IS NULL"
    )
    op.create_index(INDEX, TABLE, ["key_hash"], unique=True)


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
    for col in ("source", "revoked_at", "last_used_at", "audiences", "key_prefix", "key_hash"):
        op.drop_column(TABLE, col)
