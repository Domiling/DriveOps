"""Security primitive tests: password hashing, token hashing, strength rules."""

from __future__ import annotations

import pytest

from driveops import security
from driveops.errors import ApiError


def test_password_hash_roundtrip():
    hashed = security.hash_password("correct horse")
    assert hashed.startswith("scrypt$")
    assert security.verify_password("correct horse", hashed)
    assert not security.verify_password("wrong password", hashed)


def test_password_hash_is_salted():
    a = security.hash_password("same-password")
    b = security.hash_password("same-password")
    assert a != b  # unique salt per hash


def test_malformed_hash_fails_closed():
    assert not security.verify_password("whatever", "not-a-hash")
    assert not security.verify_password("whatever", "bcrypt$xxx")


def test_validate_password_strength():
    assert security.validate_password_strength("12345678") == "12345678"
    with pytest.raises(ApiError):
        security.validate_password_strength("short1")
    with pytest.raises(ApiError):
        security.validate_password_strength("x" * 129)
    with pytest.raises(ApiError):
        security.validate_password_strength(None)


def test_token_hash_stable_and_csrf_unique():
    assert security.hash_token("abc") == security.hash_token("abc")
    assert security.hash_token("abc") != security.hash_token("abd")
    csrf1 = security.new_csrf_token()
    csrf2 = security.new_csrf_token()
    assert csrf1 != csrf2


def test_api_token_shape():
    raw, hashed, prefix = security.new_api_token()
    assert raw.startswith("do_")
    assert hashed == security.hash_token(raw)
    assert prefix == raw[:8]
