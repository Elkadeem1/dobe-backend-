"""OAuth state token signing and verification using HMAC-SHA256."""

import base64
import hashlib
import hmac
import json
import time
from typing import Dict

from app.core.config import settings


class InvalidStateError(Exception):
    """Raised when state token is invalid, expired, or malformed."""

    pass


def _base64url_encode(data: bytes) -> str:
    """Encode bytes to base64url string (no padding)."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("utf-8")


def _base64url_decode(data: str) -> bytes:
    """Decode base64url string to bytes (add padding if needed)."""
    # Add padding if needed
    padding = 4 - (len(data) % 4)
    if padding != 4:
        data += "=" * padding
    return base64.urlsafe_b64decode(data)


def sign_state(client_id: str, nonce: str, exp: int) -> str:
    """Build a signed state token for OAuth CSRF protection.

    The token format is: base64url(payload) + "." + base64url(hmac_signature)

    Args:
        client_id: The client UUID
        nonce: The random CSRF nonce
        exp: Expiration timestamp (unix seconds)

    Returns:
        Signed state token string

    Raises:
        ValueError: If OAUTH_STATE_SIGNING_SECRET is not set
    """
    if not settings.OAUTH_STATE_SIGNING_SECRET:
        raise ValueError("OAUTH_STATE_SIGNING_SECRET must be set")

    payload = {"client_id": client_id, "nonce": nonce, "exp": exp}
    payload_json = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    payload_bytes = payload_json.encode("utf-8")

    # Compute HMAC-SHA256
    secret_bytes = settings.OAUTH_STATE_SIGNING_SECRET.encode("utf-8")
    signature = hmac.new(secret_bytes, payload_bytes, hashlib.sha256).digest()

    # Build token
    token = f"{_base64url_encode(payload_bytes)}.{_base64url_encode(signature)}"
    return token


def verify_state(token: str) -> Dict[str, any]:
    """Verify a signed state token and return the decoded payload.

    Args:
        token: The signed state token

    Returns:
        Decoded payload dict with client_id, nonce, exp

    Raises:
        InvalidStateError: If signature is invalid, token is expired or malformed
        ValueError: If OAUTH_STATE_SIGNING_SECRET is not set
    """
    if not settings.OAUTH_STATE_SIGNING_SECRET:
        raise ValueError("OAUTH_STATE_SIGNING_SECRET must be set")

    # Parse token
    parts = token.split(".")
    if len(parts) != 2:
        raise InvalidStateError("Malformed state token: must have exactly 2 parts")

    payload_b64, signature_b64 = parts

    try:
        payload_bytes = _base64url_decode(payload_b64)
        received_signature = _base64url_decode(signature_b64)
    except Exception as e:
        raise InvalidStateError(f"Malformed state token: base64 decode failed: {e}")

    # Recompute signature
    secret_bytes = settings.OAUTH_STATE_SIGNING_SECRET.encode("utf-8")
    expected_signature = hmac.new(
        secret_bytes, payload_bytes, hashlib.sha256
    ).digest()

    # Constant-time comparison
    if not hmac.compare_digest(received_signature, expected_signature):
        raise InvalidStateError("Invalid state token: signature mismatch")

    # Decode payload
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception as e:
        raise InvalidStateError(f"Malformed state token: JSON decode failed: {e}")

    # Validate payload structure
    if not isinstance(payload, dict):
        raise InvalidStateError("Malformed state token: payload must be a JSON object")
    if "client_id" not in payload or "nonce" not in payload or "exp" not in payload:
        raise InvalidStateError(
            "Malformed state token: missing required fields (client_id, nonce, exp)"
        )

    # Check expiration
    now = int(time.time())
    if payload["exp"] <= now:
        raise InvalidStateError("Expired state token")

    return payload
