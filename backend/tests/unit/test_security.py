import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from flowcore.core.security import (
    JWT_ALGORITHM,
    JWT_ISSUER,
    TokenError,
    TokenExpiredError,
    create_access_token,
    decode_access_token,
    generate_secret,
    hash_password,
    hash_secret,
    password_needs_rehash,
    secrets_match,
    verify_password,
)

SECRET = "unit-test-secret-that-is-long-enough-123"


class TestPasswords:
    def test_hash_is_salted_argon2id(self) -> None:
        first, second = hash_password("s3cret-pass"), hash_password("s3cret-pass")

        assert first.startswith("$argon2id$")
        assert first != second

    def test_verify_accepts_only_the_right_password(self) -> None:
        password_hash = hash_password("s3cret-pass")

        assert verify_password("s3cret-pass", password_hash)
        assert not verify_password("wrong-pass", password_hash)

    def test_verify_without_hash_is_false(self) -> None:
        assert not verify_password("anything", None)

    def test_verify_with_garbage_hash_is_false(self) -> None:
        assert not verify_password("anything", "not-a-hash")

    def test_fresh_hash_needs_no_rehash(self) -> None:
        assert not password_needs_rehash(hash_password("s3cret-pass"))


class TestAccessTokens:
    def test_round_trip(self) -> None:
        user_id = uuid.uuid4()

        token, expires_at = create_access_token(user_id, secret=SECRET, ttl_seconds=60)
        claims = decode_access_token(token, secret=SECRET)

        assert claims.user_id == user_id
        assert claims.expires_at == expires_at.replace(microsecond=0)

    def test_each_token_has_a_unique_id(self) -> None:
        user_id = uuid.uuid4()
        first, _ = create_access_token(user_id, secret=SECRET, ttl_seconds=60)
        second, _ = create_access_token(user_id, secret=SECRET, ttl_seconds=60)

        assert (
            decode_access_token(first, secret=SECRET).token_id
            != decode_access_token(second, secret=SECRET).token_id
        )

    def test_expired_token(self) -> None:
        past = datetime.now(UTC) - timedelta(hours=1)
        token, _ = create_access_token(uuid.uuid4(), secret=SECRET, ttl_seconds=60, now=past)

        with pytest.raises(TokenExpiredError):
            decode_access_token(token, secret=SECRET)

    def test_wrong_secret(self) -> None:
        token, _ = create_access_token(uuid.uuid4(), secret=SECRET, ttl_seconds=60)

        with pytest.raises(TokenError):
            decode_access_token(token, secret="another-secret-that-is-long-enough-456")

    def test_unsigned_token_is_rejected(self) -> None:
        claims = {"iss": JWT_ISSUER, "sub": str(uuid.uuid4()), "jti": str(uuid.uuid4())}
        now = datetime.now(UTC)
        token = jwt.encode(
            claims | {"typ": "access", "iat": now, "exp": now + timedelta(minutes=5)},
            key=None,
            algorithm="none",
        )

        with pytest.raises(TokenError):
            decode_access_token(token, secret=SECRET)

    @pytest.mark.parametrize(
        "overrides",
        [
            pytest.param({"typ": "refresh"}, id="wrong-type"),
            pytest.param({"iss": "someone-else"}, id="wrong-issuer"),
            pytest.param({"sub": "not-a-uuid"}, id="bad-subject"),
        ],
    )
    def test_invalid_claims(self, overrides: dict[str, str]) -> None:
        now = datetime.now(UTC)
        claims = {
            "iss": JWT_ISSUER,
            "sub": str(uuid.uuid4()),
            "jti": str(uuid.uuid4()),
            "typ": "access",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        }
        token = jwt.encode(claims | overrides, SECRET, algorithm=JWT_ALGORITHM)

        with pytest.raises(TokenError):
            decode_access_token(token, secret=SECRET)

    def test_garbage(self) -> None:
        with pytest.raises(TokenError):
            decode_access_token("not.a.jwt", secret=SECRET)


class TestSecrets:
    def test_generated_secrets_are_unique_and_url_safe(self) -> None:
        values = {generate_secret() for _ in range(100)}

        assert len(values) == 100
        assert all(value.replace("-", "").replace("_", "").isalnum() for value in values)

    def test_hash_matches_only_its_secret(self) -> None:
        value = generate_secret()

        assert secrets_match(value, hash_secret(value))
        assert not secrets_match(generate_secret(), hash_secret(value))
