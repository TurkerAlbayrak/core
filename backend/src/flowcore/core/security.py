"""Password hashing, JWT access tokens and opaque secret tokens.

Pure functions without database access; the auth and workspaces modules build on them.
"""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from flowcore.core.db import new_id

JWT_ALGORITHM = "HS256"
JWT_ISSUER = "flowcore"
ACCESS_TOKEN_TYPE = "access"  # noqa: S105

_password_hasher = PasswordHasher()
# Verified when the user does not exist, so a login takes the same time either way and
# response timing does not reveal which emails are registered.
_DUMMY_PASSWORD_HASH = _password_hasher.hash("dummy-password-for-timing")


# --- Passwords -------------------------------------------------------------------------


def hash_password(password: str) -> str:
    """Argon2id hash with a random salt; parameters are encoded in the result."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Constant-time check. ``password_hash=None`` burns the same time and returns False."""
    try:
        matched = _password_hasher.verify(password_hash or _DUMMY_PASSWORD_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return matched and password_hash is not None


def password_needs_rehash(password_hash: str) -> bool:
    """True when the hash was made with weaker parameters than the current ones."""
    return _password_hasher.check_needs_rehash(password_hash)


# --- Access tokens (JWT) ---------------------------------------------------------------


class TokenError(Exception):
    """The token is malformed, has a bad signature or the wrong type."""


class TokenExpiredError(TokenError):
    pass


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    user_id: uuid.UUID
    token_id: uuid.UUID
    expires_at: datetime


def create_access_token(
    user_id: uuid.UUID, *, secret: str, ttl_seconds: int, now: datetime | None = None
) -> tuple[str, datetime]:
    """Return a signed access token and its expiry.

    Workspace roles are not embedded: they are looked up per request so a role change
    takes effect immediately (ADR-0009).
    """
    issued_at = now or datetime.now(UTC)
    expires_at = issued_at + timedelta(seconds=ttl_seconds)
    claims = {
        "iss": JWT_ISSUER,
        "sub": str(user_id),
        "jti": str(new_id()),
        "typ": ACCESS_TOKEN_TYPE,
        "iat": issued_at,
        "exp": expires_at,
    }
    return jwt.encode(claims, secret, algorithm=JWT_ALGORITHM), expires_at


def decode_access_token(token: str, *, secret: str) -> AccessTokenClaims:
    try:
        claims = jwt.decode(
            token,
            secret,
            # Pinning the algorithm blocks "alg: none" and algorithm-confusion attacks.
            algorithms=[JWT_ALGORITHM],
            issuer=JWT_ISSUER,
            options={"require": ["exp", "iat", "sub", "jti", "iss"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpiredError from exc
    except jwt.InvalidTokenError as exc:
        raise TokenError from exc

    if claims.get("typ") != ACCESS_TOKEN_TYPE:
        raise TokenError
    try:
        return AccessTokenClaims(
            user_id=uuid.UUID(claims["sub"]),
            token_id=uuid.UUID(claims["jti"]),
            expires_at=datetime.fromtimestamp(claims["exp"], UTC),
        )
    except (TypeError, ValueError) as exc:
        raise TokenError from exc


# --- Opaque secrets (refresh tokens, API keys) -----------------------------------------


def generate_secret(nbytes: int = 32) -> str:
    """URL-safe random string with ``nbytes`` bytes of entropy."""
    return secrets.token_urlsafe(nbytes)


def hash_secret(value: str) -> str:
    """SHA-256 hex digest.

    Enough for high-entropy random secrets: unlike passwords they cannot be guessed, so a
    slow hash would only add latency to every request.
    """
    return hashlib.sha256(value.encode()).hexdigest()


def secrets_match(value: str, expected_hash: str) -> bool:
    return hmac.compare_digest(hash_secret(value), expected_hash)


# --- Request signatures (webhooks) ----------------------------------------------------

SIGNATURE_PREFIX = "sha256="


def sign(secret: str, body: bytes, timestamp: int) -> str:
    """The X-FlowCore-Signature header value of a request sent at ``timestamp``.

    ``sha256=<hex HMAC-SHA256 of "{timestamp}.{body}">``, with the epoch seconds that the
    request also sends as X-FlowCore-Timestamp.
    """
    signed = f"{timestamp}.".encode() + body
    return SIGNATURE_PREFIX + hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()


def signature_matches(secret: str, body: bytes, timestamp: int, signature: str) -> bool:
    # Constant time, so the response time does not reveal how much of it matched.
    expected = sign(secret, body, timestamp)
    return hmac.compare_digest(expected.encode(), signature.strip().encode())
