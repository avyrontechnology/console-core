import hashlib

from src.components.api_key.hashing import KEY_PREFIX_LENGTH, hash_api_key, key_prefix
from src.components.api_key.models import ApiKey, _fill_key_hash

RAW = "a" * 64


def test_hash_is_sha256_hex_of_raw_key():
    assert hash_api_key(RAW) == hashlib.sha256(RAW.encode()).hexdigest()
    assert len(hash_api_key(RAW)) == 64


def test_prefix_is_short_and_not_the_whole_key():
    assert key_prefix(RAW) == RAW[:KEY_PREFIX_LENGTH]
    assert len(key_prefix(RAW)) < len(RAW)


def test_insert_listener_fills_hash_and_prefix_from_key():
    key = ApiKey(key=RAW)
    _fill_key_hash(None, None, key)
    assert key.key_hash == hash_api_key(RAW)
    assert key.key_prefix == RAW[:KEY_PREFIX_LENGTH]


def test_insert_listener_generates_key_when_missing():
    key = ApiKey()
    _fill_key_hash(None, None, key)
    assert len(key.key) == 64
    assert key.key_hash == hash_api_key(key.key)


def test_insert_listener_does_not_overwrite_existing_hash():
    key = ApiKey(key=RAW, key_hash="x" * 64, key_prefix="keep")
    _fill_key_hash(None, None, key)
    assert key.key_hash == "x" * 64
    assert key.key_prefix == "keep"


def test_central_key_never_equals_what_is_stored():
    from src.components.api_key.hashing import (
        CENTRAL_KEY_PREFIX, generate_central_key, is_central_key, is_stored_placeholder, stored_key_placeholder,
    )
    raw, key_hash, prefix = generate_central_key()
    assert raw.startswith(CENTRAL_KEY_PREFIX) and is_central_key(raw)
    assert key_hash == hash_api_key(raw)
    assert raw.startswith(prefix) and prefix != raw
    placeholder = stored_key_placeholder(key_hash)
    assert is_stored_placeholder(placeholder) and raw not in placeholder
    assert generate_central_key()[0] != raw


def test_response_masks_stored_placeholder_with_prefix():
    from uuid import uuid4
    from src.components.api_key.hashing import stored_key_placeholder
    from src.components.api_key.schemas import ApiKeyResponse
    r = ApiKeyResponse(id=uuid4(), key=stored_key_placeholder("f" * 64), is_active=True,
                       partner_id=uuid4(), key_prefix="ck_live_ab12")
    assert r.key == "ck_live_ab12..."
    assert "f" * 10 not in r.key


def test_response_exposes_source_defaulting_to_console():
    from uuid import uuid4
    from src.components.api_key.schemas import ApiKeyResponse
    r = ApiKeyResponse(id=uuid4(), key="k", is_active=True, partner_id=uuid4())
    assert r.source == "console"
    r2 = ApiKeyResponse(id=uuid4(), key="engine:x", is_active=True, partner_id=uuid4(), source="engine")
    assert r2.source == "engine"
