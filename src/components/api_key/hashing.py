"""One-way hashing for API keys (spec-0090).

The raw key stays in ``ApiKey.key`` until the plaintext column is retired in a
later, dump-gated phase; ``key_hash``/``key_prefix`` are written alongside so
verifiers can move to hash lookups without a flag-day.
"""
import hashlib
import secrets

KEY_PREFIX_LENGTH = 8


def hash_api_key(raw_key: str) -> str:
    """SHA-256 hex digest of the raw key (matches Talko's partner-key hashing)."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def key_prefix(raw_key: str) -> str:
    """Short, non-secret identifier that is safe to show and log."""
    return raw_key[:KEY_PREFIX_LENGTH]


CENTRAL_KEY_PREFIX = "ck_live_"
_STORED_KEY_MARKER = "h:"


def is_central_key(raw_key: str) -> bool:
    return raw_key.startswith(CENTRAL_KEY_PREFIX)


def generate_central_key() -> tuple[str, str, str]:
    """New-format key: returns (raw_key, key_hash, key_prefix). Raw is shown once, never stored."""
    raw = f"{CENTRAL_KEY_PREFIX}{secrets.token_urlsafe(32)}"
    return raw, hash_api_key(raw), raw[: len(CENTRAL_KEY_PREFIX) + 4]


def stored_key_placeholder(key_hash: str) -> str:
    """Value for the legacy NOT NULL ``key`` column so a new-format raw key is never persisted."""
    return f"{_STORED_KEY_MARKER}{key_hash}"


ENGINE_MIRROR_MARKER = "engine:"


def is_stored_placeholder(value: str) -> bool:
    return value.startswith(_STORED_KEY_MARKER)


def engine_mirror_key(external_id: str) -> str:
    """Natural key of a view-only mirror row for an OtobaAI engine key."""
    return f"{ENGINE_MIRROR_MARKER}{external_id}"


def is_reserved_stored_value(value: str) -> bool:
    """Values we store in ``key`` that are never a presentable credential.

    A caller must not be able to authenticate by presenting one (e.g. a leaked
    hash as ``h:<hash>``), so the legacy plaintext lookup refuses them.
    """
    return value.startswith((_STORED_KEY_MARKER, ENGINE_MIRROR_MARKER))
