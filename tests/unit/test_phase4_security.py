"""Unit tests for Argon2id password hashing, JWT tokens, and auth schemas."""

from datetime import timedelta

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.security import (
    AuthConfigurationError,
    AuthenticationError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.schemas.auth import UserCreateRequest


def test_password_hashing_and_verification() -> None:
    """Passwords are hashed with Argon2id, never stored plaintext, and verify accurately."""
    raw = "SyntheticPass#2026"
    hashed = hash_password(raw)

    assert hashed != raw
    assert hashed.startswith("$argon2")
    assert verify_password(raw, hashed) is True
    assert verify_password("WrongPassword!", hashed) is False
    assert verify_password("", hashed) is False
    assert verify_password(raw, "not-a-valid-hash") is False


def test_jwt_create_validate_and_reject_expired_or_tampered(test_settings: Settings) -> None:
    """JWT creation, decoding, expiration rejection, and tamper detection work as expected."""
    token, expires_in = create_access_token(
        user_id=7,
        username="op_unit",
        role="operator",
        settings=test_settings,
    )
    assert expires_in > 0

    payload = decode_access_token(token, test_settings)
    assert payload.sub == "op_unit"
    assert payload.uid == 7
    assert payload.role == "operator"

    expired_token, _ = create_access_token(
        user_id=7,
        username="op_unit",
        role="operator",
        settings=test_settings,
        expires_delta=timedelta(seconds=-5),
    )
    with pytest.raises(AuthenticationError) as exp_err:
        decode_access_token(expired_token, test_settings)
    assert exp_err.value.code == "TOKEN_EXPIRED"

    with pytest.raises(AuthenticationError) as bad_err:
        decode_access_token(f"{token}tampered", test_settings)
    assert bad_err.value.code == "INVALID_TOKEN"


def test_missing_jwt_secret_rejected_without_hardcoded_fallback() -> None:
    """Missing or placeholder JWT_SECRET_KEY fails safely with AuthConfigurationError."""
    unconfigured = Settings(app_env="test", jwt_secret_key="CHANGE_ME_PLACEHOLDER")
    with pytest.raises(AuthConfigurationError):
        create_access_token(
            user_id=1,
            username="admin",
            role="admin",
            settings=unconfigured,
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"role": "superuser"},
        {"email": "not-an-email"},
        {"password": "short"},
        {"username": "a"},
        {"unknown_field": "nope"},
    ],
)
def test_user_create_request_validation(overrides: dict[str, object]) -> None:
    """UserCreateRequest enforces valid roles, email format, password length, and extra=forbid."""
    payload: dict[str, object] = {
        "username": "valid_user",
        "email": "valid@finai.test",
        "password": "StrongSyntheticPassword1",
        "role": "viewer",
    }
    payload.update(overrides)
    with pytest.raises(ValidationError):
        UserCreateRequest.model_validate(payload)
