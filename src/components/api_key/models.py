import uuid
from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, String, JSON, event
from sqlalchemy.orm import relationship
from sqlalchemy.dialects.postgresql import UUID

from src.components.api_key.hashing import hash_api_key, key_prefix
from src.components.database.base_model import MetaData
from src.core.db import Base
import secrets

class ApiKey(MetaData):
    __tablename__ = "console_api_keys"

    key = Column(
        String(128),
        unique=True,
        nullable=False,
        index=True,
        default=lambda: secrets.token_hex(32)  # 64-character random key
    )
    scopes = Column(JSON, nullable=True)
    user_context = Column(JSON, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    # Epoch ms expiry; NULL = never expires (legacy keys). Checked on every use.
    expires_at = Column(BigInteger, nullable=True, index=True)
    partner_id = Column(
        UUID(as_uuid=True),
        ForeignKey("console_partners.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # spec-0090: hash-only verification columns, written on insert (see listener below).
    key_hash = Column(String(64), unique=True, nullable=True, index=True)
    key_prefix = Column(String(16), nullable=True)
    # Which products may accept this key, e.g. ["talko", "obotaai"]; NULL = legacy/all.
    audiences = Column(JSON, nullable=True)
    last_used_at = Column(BigInteger, nullable=True)  # epoch ms
    revoked_at = Column(BigInteger, nullable=True)  # epoch ms
    # "console" (issued here) or "engine" (view-only mirror of an OtobaAI key).
    source = Column(String(16), nullable=False, default="console", server_default="console")

    # Relationship to Partner
    partner = relationship("Partner", back_populates="api_keys")

    def __repr__(self):
        return f"<ApiKey(key={self.key}, active={self.is_active})>"


@event.listens_for(ApiKey, "before_insert")
def _fill_key_hash(mapper, connection, target):
    """Every creation path gets key_hash/key_prefix without each caller remembering to."""
    if target.source == "engine":
        return  # view-only mirror row: no credential of ours to hash
    if target.key is None:
        target.key = secrets.token_hex(32)
    if target.key_hash is None:
        target.key_hash = hash_api_key(target.key)
    if target.key_prefix is None:
        target.key_prefix = key_prefix(target.key)
