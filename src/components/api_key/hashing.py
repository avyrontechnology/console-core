"""One-way hashing for API keys (spec-0090).

The raw key stays in ``ApiKey.key`` until the plaintext column is retired in a
later, dump-gated phase; ``key_hash``/``key_prefix`` are written alongside so
verifiers can move to hash lookups without a flag-day.
"""
import hashlib

KEY_PREFIX_LENGTH = 8


def hash_api_key(raw_key: str) -> str:
    """SHA-256 hex digest of the raw key (matches Talko's partner-key hashing)."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def key_prefix(raw_key: str) -> str:
    """Short, non-secret identifier that is safe to show and log."""
    return raw_key[:KEY_PREFIX_LENGTH]
