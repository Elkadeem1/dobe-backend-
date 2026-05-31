"""Crypto tests for OAuth state token signing and verification.

Per CLAUDE.md coding rule #20: every crypto path must have hand-verified tests
that check the cryptographic invariant against a known-good reference value.
"""

import time
from unittest.mock import patch

import pytest

from app.services.oauth_state import (
    InvalidStateError,
    sign_state,
    verify_state,
)


# Fixed test secret for reproducible crypto tests
TEST_SECRET = "test-signing-secret-for-oauth-state-tokens"


@pytest.fixture
def mock_settings():
    """Mock settings with a fixed signing secret."""
    with patch("app.services.oauth_state.settings") as mock:
        mock.OAUTH_STATE_SIGNING_SECRET = TEST_SECRET
        yield mock


def test_sign_and_verify_round_trip(mock_settings):
    """Test that sign_state then verify_state returns the original payload."""
    client_id = "550e8400-e29b-41d4-a716-446655440000"
    nonce = "test-nonce-12345"
    exp = int(time.time()) + 600  # 10 minutes from now

    # Sign the state
    token = sign_state(client_id=client_id, nonce=nonce, exp=exp)

    # Verify should return the original payload
    payload = verify_state(token)

    assert payload["client_id"] == client_id
    assert payload["nonce"] == nonce
    assert payload["exp"] == exp


def test_verify_rejects_tampered_signature(mock_settings):
    """Test that verify_state rejects a token with a tampered signature.

    A 32-byte HMAC-SHA256 signature base64url-encodes to 43 unpadded chars
    (43 * 6 = 258 bits), so the last char only meaningfully encodes 4 bits;
    flipping it can leave the decoded bytes unchanged. To guarantee a real
    change we decode the signature, flip a bit in the FIRST byte, and
    re-encode — then assert the encoded form actually differs.
    """
    import base64

    client_id = "550e8400-e29b-41d4-a716-446655440000"
    nonce = "test-nonce-12345"
    exp = int(time.time()) + 600

    token = sign_state(client_id=client_id, nonce=nonce, exp=exp)
    payload_b64, signature_b64 = token.split(".")

    # base64url decode (pad to multiple of 4)
    padded = signature_b64 + "=" * (-len(signature_b64) % 4)
    sig_bytes = bytearray(base64.urlsafe_b64decode(padded))
    sig_bytes[0] ^= 0x01  # flip lowest bit of first byte — guaranteed byte change
    tampered_signature = (
        base64.urlsafe_b64encode(bytes(sig_bytes)).rstrip(b"=").decode()
    )

    assert tampered_signature != signature_b64, (
        "Tampering did not change the encoded signature — test setup is broken."
    )

    tampered_token = f"{payload_b64}.{tampered_signature}"

    with pytest.raises(InvalidStateError, match="signature mismatch"):
        verify_state(tampered_token)


def test_verify_rejects_expired_token(mock_settings):
    """Test that verify_state rejects an expired token (exp in the past)."""
    client_id = "550e8400-e29b-41d4-a716-446655440000"
    nonce = "test-nonce-12345"
    exp = int(time.time()) - 10  # 10 seconds in the past

    # Sign an expired token
    token = sign_state(client_id=client_id, nonce=nonce, exp=exp)

    # Verify should reject because exp is in the past
    with pytest.raises(InvalidStateError, match="Expired state token"):
        verify_state(token)


def test_verify_rejects_malformed_token_missing_part(mock_settings):
    """Test that verify_state rejects a malformed token (missing signature part)."""
    malformed_token = "eyJjbGllbnRfaWQiOiJ0ZXN0In0"  # only payload, no signature

    with pytest.raises(InvalidStateError, match="must have exactly 2 parts"):
        verify_state(malformed_token)


def test_verify_rejects_malformed_token_invalid_base64(mock_settings):
    """Test that verify_state rejects a token with invalid base64."""
    malformed_token = "!!!invalid-base64!!!.!!!invalid-base64!!!"

    with pytest.raises(InvalidStateError, match="base64 decode failed"):
        verify_state(malformed_token)


def test_verify_rejects_malformed_token_invalid_json(mock_settings):
    """Test that verify_state rejects a token with invalid JSON payload."""
    import base64

    # Build a token with valid base64 but invalid JSON
    invalid_json_bytes = b"not valid json"
    payload_b64 = base64.urlsafe_b64encode(invalid_json_bytes).rstrip(b"=").decode()

    # We need a valid signature for this invalid payload
    import hashlib
    import hmac

    secret_bytes = TEST_SECRET.encode("utf-8")
    signature = hmac.new(secret_bytes, invalid_json_bytes, hashlib.sha256).digest()
    signature_b64 = base64.urlsafe_b64encode(signature).rstrip(b"=").decode()

    token = f"{payload_b64}.{signature_b64}"

    with pytest.raises(InvalidStateError, match="JSON decode failed"):
        verify_state(token)


def test_verify_rejects_missing_required_fields(mock_settings):
    """Test that verify_state rejects a token missing required fields."""
    import base64
    import hashlib
    import hmac
    import json

    # Build a token with valid JSON but missing 'nonce' field
    payload = {"client_id": "test-client", "exp": int(time.time()) + 600}
    payload_json = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    payload_bytes = payload_json.encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload_bytes).rstrip(b"=").decode()

    secret_bytes = TEST_SECRET.encode("utf-8")
    signature = hmac.new(secret_bytes, payload_bytes, hashlib.sha256).digest()
    signature_b64 = base64.urlsafe_b64encode(signature).rstrip(b"=").decode()

    token = f"{payload_b64}.{signature_b64}"

    with pytest.raises(
        InvalidStateError, match="missing required fields.*client_id.*nonce.*exp"
    ):
        verify_state(token)


def test_sign_state_raises_without_secret():
    """Test that sign_state raises ValueError if signing secret is not set."""
    with patch("app.services.oauth_state.settings") as mock:
        mock.OAUTH_STATE_SIGNING_SECRET = None

        with pytest.raises(ValueError, match="OAUTH_STATE_SIGNING_SECRET must be set"):
            sign_state(
                client_id="test-client",
                nonce="test-nonce",
                exp=int(time.time()) + 600,
            )


def test_verify_state_raises_without_secret():
    """Test that verify_state raises ValueError if signing secret is not set."""
    with patch("app.services.oauth_state.settings") as mock:
        mock.OAUTH_STATE_SIGNING_SECRET = None

        with pytest.raises(ValueError, match="OAUTH_STATE_SIGNING_SECRET must be set"):
            verify_state("some.token")


def test_known_good_reference_value(mock_settings):
    """Test against a known-good reference value to detect regression.

    This test uses fixed inputs and verifies the signature matches a
    pre-computed value, ensuring the HMAC implementation hasn't changed.
    """
    # Fixed inputs
    client_id = "550e8400-e29b-41d4-a716-446655440000"
    nonce = "fixed-nonce-value"
    exp = 9999999999  # Far future timestamp to avoid expiration

    # Generate token
    token = sign_state(client_id=client_id, nonce=nonce, exp=exp)

    # The token should be deterministic for these inputs
    # Expected value computed with TEST_SECRET and the above inputs
    expected_token = "eyJjbGllbnRfaWQiOiI1NTBlODQwMC1lMjliLTQxZDQtYTcxNi00NDY2NTU0NDAwMDAiLCJleHAiOjk5OTk5OTk5OTksIm5vbmNlIjoiZml4ZWQtbm9uY2UtdmFsdWUifQ.5aqCMz1QNdPIrtrGUWeS5tzpqGZQcGACPbnale6-uWQ"

    # Verify the token matches the expected reference value
    assert token == expected_token, (
        f"Token signature changed. If this is intentional, update the reference.\n"
        f"Expected: {expected_token}\n"
        f"Got:      {token}"
    )

    # Also verify it can be verified and returns correct payload
    payload = verify_state(token)
    assert payload["client_id"] == client_id
    assert payload["nonce"] == nonce
    assert payload["exp"] == exp
