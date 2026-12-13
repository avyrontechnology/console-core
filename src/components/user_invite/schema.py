from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class InviteResponse(BaseModel):
    id: UUID
    email: str
    name: Optional[str] = None
    partner_id: UUID
    role_id: UUID
    expires_at: int
    accepted: bool

    model_config = ConfigDict(from_attributes=True)
