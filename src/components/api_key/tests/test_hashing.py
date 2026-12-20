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
