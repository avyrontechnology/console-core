"""add_partner_invites

Revision ID: 2f79567dd3f2
Revises: a91f3c7d2e44
Create Date: 2026-12-14 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlalchemy_utils
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '2f79567dd3f2'
down_revision: Union[str, None] = 'a91f3c7d2e44'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('console_partner_invites',
    sa.Column('email', sqlalchemy_utils.types.email.EmailType(length=255), nullable=False),
    sa.Column('name', sa.String(length=56), nullable=True),
    sa.Column('partner_id', sa.UUID(), nullable=False),
    sa.Column('role_id', sa.UUID(), nullable=False),
    sa.Column('invited_by', sa.UUID(), nullable=True),
    sa.Column('token_hash', sa.String(length=128), nullable=False),
    sa.Column('expires_at', sa.BigInteger(), nullable=False),
    sa.Column('accepted', sa.Boolean(), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('deleted_by', sa.UUID(), nullable=True),
    sa.Column('description', sa.String(length=200), nullable=True),
    sa.Column('additional_info', postgresql.JSON(astext_type=sa.Text()), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.BigInteger(), nullable=False),
    sa.Column('updated_at', sa.BigInteger(), nullable=True),
    sa.Column('deleted_at', sa.BigInteger(), nullable=True),
    sa.ForeignKeyConstraint(['invited_by'], ['console_users.id'], ),
    sa.ForeignKeyConstraint(['partner_id'], ['console_partners.id'], ),
    sa.ForeignKeyConstraint(['role_id'], ['console_role.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('token_hash')
    )
    op.create_index(op.f('ix_console_partner_invites_email'), 'console_partner_invites', ['email'], unique=False)
    op.create_index(op.f('ix_console_partner_invites_partner_id'), 'console_partner_invites', ['partner_id'], unique=False)
    op.create_index(op.f('ix_console_partner_invites_token_hash'), 'console_partner_invites', ['token_hash'], unique=False)
    op.create_index(op.f('ix_console_partner_invites_accepted'), 'console_partner_invites', ['accepted'], unique=False)
    op.create_index(op.f('ix_console_partner_invites_updated_by'), 'console_partner_invites', ['updated_by'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_console_partner_invites_updated_by'), table_name='console_partner_invites')
    op.drop_index(op.f('ix_console_partner_invites_accepted'), table_name='console_partner_invites')
    op.drop_index(op.f('ix_console_partner_invites_token_hash'), table_name='console_partner_invites')
    op.drop_index(op.f('ix_console_partner_invites_partner_id'), table_name='console_partner_invites')
    op.drop_index(op.f('ix_console_partner_invites_email'), table_name='console_partner_invites')
    op.drop_table('console_partner_invites')
