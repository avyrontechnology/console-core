from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy_utils import EmailType, force_auto_coercion

from src.components.database.base_model import MetaData

force_auto_coercion()


class PartnerInvite(MetaData):
    __tablename__ = "console_partner_invites"

    email = Column(EmailType, nullable=False, index=True)
    name = Column(String(56), nullable=True)
    partner_id = Column(UUID(as_uuid=True), ForeignKey("console_partners.id"), nullable=False, index=True)
    role_id = Column(UUID(as_uuid=True), ForeignKey("console_role.id"), nullable=False)
    invited_by = Column(UUID(as_uuid=True), ForeignKey("console_users.id"), nullable=True)
    token_hash = Column(String(128), nullable=False, unique=True, index=True)
    expires_at = Column(BigInteger, nullable=False)
    accepted = Column(Boolean, default=False, index=True)
