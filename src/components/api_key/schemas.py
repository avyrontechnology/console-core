from uuid import UUID
from pydantic import BaseModel, ConfigDict, model_validator
from src.components.api_key.hashing import is_stored_placeholder
from typing import Optional, List, Dict


class ApiKeyResponse(BaseModel):
    id: UUID
    key: str
    description: Optional[str] = None
    scopes: Optional[List[str]] = None
    user_context: Optional[Dict] = None
    is_active: bool
    expires_at: Optional[int] = None
    partner_id: UUID
    audiences: Optional[List[str]] = None
    key_prefix: Optional[str] = None
    created_at: Optional[int] = None
    # "console" = issued here and usable; "engine" = view-only mirror of an OtobaAI key.
    source: Optional[str] = "console"

    model_config = ConfigDict(
        from_attributes=True,
    )

    @model_validator(mode="after")
    def _mask_hashed_key(self):
        if self.source is None:  # not yet flushed: the column default is "console"
            self.source = "console"
        # New-format keys keep only a hash; show the prefix, never the stored placeholder.
        if is_stored_placeholder(self.key):
            self.key = f"{self.key_prefix or ''}..."
        return self


class ApiKeyGenerateRequest(BaseModel):
    """Optional body for the generate/rotate endpoint.

    ``user_context`` must be exactly ``{"user_id": <uuid>}`` (a real user of the
    partner); when omitted it is auto-derived from the caller.
    ``expires_at`` is epoch ms; omitted/None = never expires (legacy).
    """

    scopes: Optional[List[str]] = None
    user_context: Optional[Dict] = None
    expires_at: Optional[int] = None


class ApiKeyCreateRequest(BaseModel):
    """Body for POST /api_keys (multi-key: creates an additional key,
    doesn't rotate/inactivate any existing one).

    ``description`` labels the key (e.g. "Obotaai integration") so a partner
    with several keys can tell them apart when listing.
    """

    description: Optional[str] = None
    scopes: Optional[List[str]] = None
    user_context: Optional[Dict] = None
    expires_at: Optional[int] = None
    # When set, issues a new-format ``ck_live_`` key (hash-only storage) limited to these products.
    audiences: Optional[List[str]] = None


class ApiKeyUpdateRequest(BaseModel):
    """Body for the in-place metadata update endpoint (PATCH /api_key).

    A field left as ``None`` is not touched. ``scopes: []`` clears scopes.
    ``user_context`` must be exactly ``{"user_id": <uuid>}`` (a real user of the
    partner) — no other keys are accepted.
    """

    scopes: Optional[List[str]] = None
    user_context: Optional[Dict] = None
    expires_at: Optional[int] = None
