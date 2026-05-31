"""Hand-verified tests for ES256/JWKS JWT verification (Coding Rule #20).

Generates a real EC P-256 keypair per test, signs tokens with the private key,
seeds the JWKS cache with the matching public key, and verifies the verifier's
behavior against known cryptographic invariants. No network access — JWKS fetch
is mocked. Algorithm confusion attacks (alg=none, alg=HS256) MUST fail.
"""

import asyncio
import json
import time
from typing import Any, Dict, Tuple
from unittest.mock import AsyncMock, patch

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from jwt import PyJWK
from jwt.algorithms import ECAlgorithm

from app.services import jwt_verifier
from app.services.jwt_verifier import (
    InvalidTokenError,
    _set_jwks_for_testing,
    jwks_client,
    verify_token,
)


TEST_SUPABASE_URL = "https://test-project.supabase.co"
TEST_ISSUER = f"{TEST_SUPABASE_URL}/auth/v1"
TEST_AUDIENCE = "authenticated"
TEST_SUB = "11111111-1111-1111-1111-111111111111"
TEST_KID = "test-kid-1"


def _new_keypair() -> Tuple[ec.EllipticCurvePrivateKey, PyJWK, Dict[str, Any]]:
    """Generate an EC P-256 keypair and return (private_key, public_pyjwk, jwk_dict)."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = private_key.public_key()
    jwk_dict = json.loads(ECAlgorithm.to_jwk(public_key))
    jwk_dict.update({"kid": TEST_KID, "alg": "ES256", "use": "sig"})
    return private_key, PyJWK(jwk_dict), jwk_dict


def _make_token(
    private_key: ec.EllipticCurvePrivateKey,
    *,
    aud: str = TEST_AUDIENCE,
    iss: str = TEST_ISSUER,
    exp_offset: int = 600,
    kid: str = TEST_KID,
    sub: str = TEST_SUB,
    alg: str = "ES256",
    key_override: Any = None,
) -> str:
    """Build a signed JWT for tests."""
    now = int(time.time())
    payload = {
        "sub": sub,
        "aud": aud,
        "iss": iss,
        "exp": now + exp_offset,
        "iat": now,
        "role": "authenticated",
        "email": "user@example.com",
    }
    headers = {"kid": kid, "typ": "JWT"}
    key = key_override if key_override is not None else private_key
    return jwt.encode(payload, key=key, algorithm=alg, headers=headers)


@pytest.fixture(autouse=True)
def _configure_settings():
    """Point settings at a fake Supabase URL and audience for every test."""
    with patch.object(jwt_verifier.settings, "SUPABASE_URL", TEST_SUPABASE_URL), patch.object(
        jwt_verifier.settings, "SUPABASE_JWT_AUDIENCE", TEST_AUDIENCE
    ):
        jwks_client.clear()
        yield
        jwks_client.clear()


@pytest.fixture
def keypair():
    """Generate a fresh keypair and seed it into the JWKS cache."""
    private_key, public_jwk, _ = _new_keypair()
    _set_jwks_for_testing({TEST_KID: public_jwk})
    return private_key, public_jwk


def _run(coro):
    return asyncio.run(coro)


def test_valid_token_accepted(keypair):
    private_key, _ = keypair
    token = _make_token(private_key)

    payload = _run(verify_token(token))

    assert payload["sub"] == TEST_SUB
    assert payload["aud"] == TEST_AUDIENCE
    assert payload["iss"] == TEST_ISSUER


def test_token_signed_by_different_key_rejected(keypair):
    """Algorithm OK, kid OK, but signed by a different EC key → invalid signature."""
    _, _ = keypair
    other_private = ec.generate_private_key(ec.SECP256R1())
    token = _make_token(other_private)

    with pytest.raises(InvalidTokenError):
        _run(verify_token(token))


def test_expired_token_rejected(keypair):
    private_key, _ = keypair
    token = _make_token(private_key, exp_offset=-10)

    with pytest.raises(InvalidTokenError):
        _run(verify_token(token))


def test_wrong_audience_rejected(keypair):
    private_key, _ = keypair
    token = _make_token(private_key, aud="some-other-audience")

    with pytest.raises(InvalidTokenError):
        _run(verify_token(token))


def test_wrong_issuer_rejected(keypair):
    private_key, _ = keypair
    token = _make_token(private_key, iss="https://attacker.example.com/auth/v1")

    with pytest.raises(InvalidTokenError):
        _run(verify_token(token))


def test_alg_none_rejected(keypair):
    """Algorithm-confusion attack: token claims alg=none. Must fail."""
    _, _ = keypair
    # PyJWT requires key=None and a special encode path for the "none" algorithm.
    now = int(time.time())
    payload = {
        "sub": TEST_SUB,
        "aud": TEST_AUDIENCE,
        "iss": TEST_ISSUER,
        "exp": now + 600,
        "iat": now,
    }
    token = jwt.encode(
        payload, key="", algorithm="none", headers={"kid": TEST_KID, "typ": "JWT"}
    )

    with pytest.raises(InvalidTokenError):
        _run(verify_token(token))


def test_hs256_confusion_rejected(keypair):
    """Algorithm-confusion attack: token uses HS256 but verifier is pinned to ES256.

    The classic asymmetric-to-symmetric confusion attack tries to sign with HS256
    using the server's public key as the HMAC secret. PyJWT's encoder refuses to
    use a PEM as an HMAC secret, so we use an arbitrary secret — the verifier's
    job here is to reject ANY HS256 token because algorithms=["ES256"] is pinned.
    """
    _, _ = keypair
    now = int(time.time())
    payload = {
        "sub": TEST_SUB,
        "aud": TEST_AUDIENCE,
        "iss": TEST_ISSUER,
        "exp": now + 600,
        "iat": now,
    }
    token = jwt.encode(
        payload,
        key="attacker-chosen-secret",
        algorithm="HS256",
        headers={"kid": TEST_KID, "typ": "JWT"},
    )

    with pytest.raises(InvalidTokenError):
        _run(verify_token(token))


def test_missing_kid_rejected(keypair):
    """Token without a kid header is rejected (we can't look up a signing key)."""
    private_key, _ = keypair
    now = int(time.time())
    payload = {
        "sub": TEST_SUB,
        "aud": TEST_AUDIENCE,
        "iss": TEST_ISSUER,
        "exp": now + 600,
    }
    token = jwt.encode(payload, key=private_key, algorithm="ES256", headers={"typ": "JWT"})

    with pytest.raises(InvalidTokenError):
        _run(verify_token(token))


def test_unknown_kid_triggers_one_refetch_then_rejects():
    """On unknown kid, JWKS is refetched once. If still missing, reject. Network is mocked."""
    private_key, public_jwk, jwk_dict = _new_keypair()

    # Cache starts empty; the verifier should fetch JWKS once. The mocked endpoint
    # returns a JWKS with a DIFFERENT kid, so the lookup still fails.
    other_jwk = dict(jwk_dict)
    other_jwk["kid"] = "different-kid"
    mock_response = AsyncMock()
    mock_response.raise_for_status = lambda: None
    mock_response.json = lambda: {"keys": [other_jwk]}

    token = _make_token(private_key, kid="missing-kid")

    with patch("app.services.jwt_verifier.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.__aenter__.return_value = mock_client
        mock_client.__aexit__.return_value = None
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        with pytest.raises(InvalidTokenError):
            _run(verify_token(token))

        # Exactly one fetch attempt — no retry storm.
        assert mock_client.get.call_count == 1


def test_unknown_kid_refetch_then_succeeds():
    """If the refetched JWKS contains the missing kid, verification succeeds."""
    private_key, public_jwk, jwk_dict = _new_keypair()
    mock_response = AsyncMock()
    mock_response.raise_for_status = lambda: None
    mock_response.json = lambda: {"keys": [jwk_dict]}

    token = _make_token(private_key)

    with patch("app.services.jwt_verifier.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.__aenter__.return_value = mock_client
        mock_client.__aexit__.return_value = None
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        payload = _run(verify_token(token))
        assert payload["sub"] == TEST_SUB
        assert mock_client.get.call_count == 1
