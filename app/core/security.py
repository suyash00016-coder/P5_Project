"""Password hashing, JWT access tokens, and standardized auth exceptions."""

from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from jose import ExpiredSignatureError, JWTError, jwt
from pydantic import BaseModel, ConfigDict, ValidationError

from app.core.config import Settings

UserRole = Literal["admin", "operator", "viewer"]
_PASSWORD_HASHER = PasswordHasher()


class AuthenticationError(Exception):
    """Raised when credentials or JWT access tokens fail validation (HTTP 401)."""

    def __init__(self, *, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = 401


class AuthorizationError(Exception):
    """Raised when an authenticated user lacks required role permissions (HTTP 403)."""

    def __init__(
        self,
        *,
        code: str = "FORBIDDEN",
        message: str = "Insufficient permissions for this operation.",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = 403


class AuthConfigurationError(Exception):
    """Raised when JWT signing configuration is missing without leaking secrets."""

    def __init__(self) -> None:
        super().__init__("Authentication configuration is incomplete.")
        self.code = "AUTH_CONFIGURATION_ERROR"
        self.message = "Authentication service is not configured."
        self.http_status = 503


class TokenPayload(BaseModel):
    """Validated JWT claims model."""

    model_config = ConfigDict(extra="ignore")

    sub: str
    uid: int
    role: UserRole
    exp: int
    iat: int
    jti: str


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    if not plain_password:
        raise ValueError("Password must not be empty.")
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    if not plain_password or not password_hash:
        return False
    try:
        return _PASSWORD_HASHER.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def create_access_token(
    *,
    user_id: int,
    username: str,
    role: UserRole,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """Create a signed JWT access token and return (token, expires_in_seconds)."""
    try:
        secret_key = settings.get_jwt_secret_key()
    except RuntimeError as exc:
        raise AuthConfigurationError() from exc

    now = datetime.now(timezone.utc)
    delta = expires_delta or timedelta(minutes=settings.jwt_access_token_expire_minutes)
    expires_at = now + delta
    claims = {
        "sub": username,
        "uid": user_id,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": uuid4().hex,
    }
    token = jwt.encode(claims, secret_key, algorithm=settings.jwt_algorithm)
    expires_in = max(1, int(delta.total_seconds()))
    return token, expires_in


def decode_access_token(token: str, settings: Settings) -> TokenPayload:
    """Validate and decode a signed JWT access token."""
    try:
        secret_key = settings.get_jwt_secret_key()
    except RuntimeError as exc:
        raise AuthConfigurationError() from exc

    try:
        raw_claims = jwt.decode(
            token,
            secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require_exp": True, "require_sub": True},
        )
        return TokenPayload.model_validate(raw_claims)
    except ExpiredSignatureError as exc:
        raise AuthenticationError(
            code="TOKEN_EXPIRED",
            message="Access token has expired.",
        ) from exc
    except (JWTError, ValidationError) as exc:
        raise AuthenticationError(
            code="INVALID_TOKEN",
            message="Invalid authentication credentials.",
        ) from exc
