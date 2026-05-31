"""FastAPI dependencies for authenticated endpoints."""

import logging
import uuid
from typing import Optional

from fastapi import Header, HTTPException

from app.services.jwt_verifier import InvalidTokenError, verify_token
from app.services.supabase_client import supabase_client

logger = logging.getLogger(__name__)


async def get_current_client_id(
    authorization: Optional[str] = Header(default=None),
) -> str:
    """Resolve the authenticated client_id from a Supabase JWT.

    1. Parses "Bearer <token>" from the Authorization header.
    2. Verifies the token via ES256/JWKS (see Decision #019).
    3. Looks up the matching user_profile by `sub` and returns its client_id.

    Raises 401 on any failure. Internal detail is logged with an error_id; the
    client only sees a generic message.
    """
    error_id = str(uuid.uuid4())

    if not authorization:
        logger.warning(
            "Missing Authorization header",
            extra={"error_id": error_id},
        )
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "error_id": error_id},
        )

    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        logger.warning(
            "Malformed Authorization header",
            extra={"error_id": error_id},
        )
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "error_id": error_id},
        )

    token = parts[1]

    try:
        payload = await verify_token(token)
    except InvalidTokenError as exc:
        logger.warning(
            "JWT verification failed",
            extra={"error_id": error_id, "reason": str(exc)},
        )
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "error_id": error_id},
        )
    except Exception as exc:
        logger.error(
            "Unexpected error during JWT verification",
            extra={"error_id": error_id, "error": str(exc)},
            exc_info=True,
        )
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "error_id": error_id},
        )

    user_id = payload.get("sub")
    if not user_id:
        logger.warning(
            "JWT payload missing sub",
            extra={"error_id": error_id},
        )
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "error_id": error_id},
        )

    try:
        client_id = await supabase_client.get_client_id_for_user(user_id)
    except Exception as exc:
        logger.error(
            "Failed to look up user_profile",
            extra={"error_id": error_id, "error": str(exc)},
            exc_info=True,
        )
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "error_id": error_id},
        )

    if not client_id:
        logger.warning(
            "No user_profile for authenticated user",
            extra={"error_id": error_id, "sub": user_id},
        )
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "error_id": error_id},
        )

    return client_id
