"""Supabase JWT verification via ES256 + JWKS (Decision #019).

Verifies tokens issued by Supabase Auth using asymmetric ES256 signatures.
Public keys are fetched from <SUPABASE_URL>/auth/v1/.well-known/jwks.json and
cached in memory keyed by kid. On a kid miss, the JWKS is refetched once.
"""

import asyncio
import logging
from typing import Any, Dict, Optional

import httpx
import jwt
from jwt import PyJWK, PyJWKClientError

from app.core.config import settings

logger = logging.getLogger(__name__)


class InvalidTokenError(Exception):
    """Raised when a token fails verification for any reason."""


class JWKSClient:
    """Async JWKS client with in-memory key cache keyed by kid."""

    def __init__(self) -> None:
        self._keys: Dict[str, PyJWK] = {}
        self._lock = asyncio.Lock()

    async def _fetch_jwks(self) -> None:
        """Fetch the JWKS document and rebuild the kid -> PyJWK cache."""
        jwks_url = settings.supabase_jwks_url
        if not jwks_url:
            raise InvalidTokenError("SUPABASE_URL not configured")

        async with httpx.AsyncClient() as client:
            response = await client.get(jwks_url, timeout=10.0)
            response.raise_for_status()
            jwks = response.json()

        new_keys: Dict[str, PyJWK] = {}
        for jwk_dict in jwks.get("keys", []):
            try:
                key = PyJWK(jwk_dict)
            except (PyJWKClientError, Exception):
                continue
            kid = jwk_dict.get("kid")
            if kid:
                new_keys[kid] = key
        self._keys = new_keys

    async def get_signing_key(self, kid: str) -> PyJWK:
        """Return the PyJWK for `kid`, refetching JWKS once on miss."""
        if kid in self._keys:
            return self._keys[kid]

        async with self._lock:
            if kid in self._keys:
                return self._keys[kid]
            await self._fetch_jwks()

        if kid not in self._keys:
            raise InvalidTokenError(f"Unknown kid: {kid}")
        return self._keys[kid]

    def clear(self) -> None:
        """Drop the cached keys (used by tests)."""
        self._keys = {}


jwks_client = JWKSClient()


async def verify_token(token: str) -> Dict[str, Any]:
    """Verify a Supabase-issued JWT and return its decoded payload.

    - Pinned to algorithms=["ES256"]; alg=none and HS256 confusion are rejected.
    - Enforces aud (settings.SUPABASE_JWT_AUDIENCE) and iss (derived from
      SUPABASE_URL). PyJWT checks exp automatically.
    """
    issuer = settings.supabase_jwt_issuer
    if not issuer:
        raise InvalidTokenError("SUPABASE_URL not configured")

    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise InvalidTokenError("malformed token header") from exc

    kid = header.get("kid")
    if not kid:
        raise InvalidTokenError("token header missing kid")

    signing_key = await jwks_client.get_signing_key(kid)

    try:
        payload = jwt.decode(
            token,
            key=signing_key.key,
            algorithms=["ES256"],
            audience=settings.SUPABASE_JWT_AUDIENCE,
            issuer=issuer,
            options={"require": ["exp", "aud", "iss", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise InvalidTokenError(str(exc)) from exc

    return payload


def _set_jwks_for_testing(keys: Optional[Dict[str, PyJWK]]) -> None:
    """Test hook: seed the JWKS cache with a known kid -> PyJWK mapping."""
    jwks_client._keys = dict(keys) if keys else {}
