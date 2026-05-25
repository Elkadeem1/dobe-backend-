"""Meta OAuth endpoints."""

import logging
import secrets
import time
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import RedirectResponse

from app.core.config import settings
from app.services.oauth_state import sign_state
from app.services.supabase_client import supabase_client

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/meta")


@router.get("/initiate")
async def initiate_meta_oauth(
    # TODO: Replace with verified client_id from Supabase JWT after auth middleware is implemented
    client_id: str = Query(..., description="Client UUID (temporary query param)"),
):
    """Initiate Meta OAuth 2.0 flow.

    Generates a CSRF-protected state token, stores it in the database, and
    redirects to Facebook's OAuth dialog.

    Args:
        client_id: The client UUID (TEMPORARY — will come from verified JWT later)

    Returns:
        302 redirect to Facebook OAuth dialog

    Raises:
        HTTPException: 400 if client_id is invalid, 500 on internal errors
    """
    error_id = str(uuid.uuid4())

    try:
        # Validate client_id is a valid UUID
        try:
            uuid.UUID(client_id)
        except ValueError:
            logger.warning(
                "Invalid client_id format",
                extra={"error_id": error_id, "client_id": client_id},
            )
            raise HTTPException(
                status_code=400,
                detail={"error": "invalid_client_id", "error_id": error_id},
            )

        # Validate required config
        if not settings.META_APP_ID:
            logger.error(
                "META_APP_ID not configured", extra={"error_id": error_id}
            )
            raise HTTPException(
                status_code=500,
                detail={"error": "configuration_error", "error_id": error_id},
            )
        if not settings.META_OAUTH_REDIRECT_URI:
            logger.error(
                "META_OAUTH_REDIRECT_URI not configured",
                extra={"error_id": error_id},
            )
            raise HTTPException(
                status_code=500,
                detail={"error": "configuration_error", "error_id": error_id},
            )
        if not settings.META_OAUTH_SCOPES:
            logger.error(
                "META_OAUTH_SCOPES not configured", extra={"error_id": error_id}
            )
            raise HTTPException(
                status_code=500,
                detail={"error": "configuration_error", "error_id": error_id},
            )
        if not settings.OAUTH_STATE_SIGNING_SECRET:
            logger.error(
                "OAUTH_STATE_SIGNING_SECRET not configured",
                extra={"error_id": error_id},
            )
            raise HTTPException(
                status_code=500,
                detail={"error": "configuration_error", "error_id": error_id},
            )

        # Generate cryptographically random nonce
        nonce = secrets.token_urlsafe(32)

        # Compute expiration (10 minutes from now)
        now = datetime.utcnow()
        expires_at = now + timedelta(seconds=600)
        exp_timestamp = int(time.time()) + 600

        # Insert nonce into database
        try:
            await supabase_client.insert_oauth_state_nonce(
                nonce=nonce,
                client_id=client_id,
                expires_at=expires_at,
            )
        except Exception as e:
            logger.error(
                "Failed to insert oauth_state_nonce",
                extra={"error_id": error_id, "error": str(e)},
                exc_info=True,
            )
            raise HTTPException(
                status_code=500,
                detail={"error": "database_error", "error_id": error_id},
            )

        # Build signed state token
        try:
            state_token = sign_state(
                client_id=client_id, nonce=nonce, exp=exp_timestamp
            )
        except Exception as e:
            logger.error(
                "Failed to sign state token",
                extra={"error_id": error_id, "error": str(e)},
                exc_info=True,
            )
            raise HTTPException(
                status_code=500,
                detail={"error": "signing_error", "error_id": error_id},
            )

        # Build Facebook OAuth dialog URL
        # Per docs/04-meta-api-contracts.md section 2.1
        oauth_params = {
            "client_id": settings.META_APP_ID,
            "redirect_uri": settings.META_OAUTH_REDIRECT_URI,
            "state": state_token,
            "scope": settings.META_OAUTH_SCOPES,
            "response_type": "code",
        }
        oauth_url = f"https://www.facebook.com/{settings.META_GRAPH_API_VERSION}/dialog/oauth?{urlencode(oauth_params)}"

        logger.info(
            "OAuth initiate successful",
            extra={
                "client_id": client_id,
                "nonce": nonce,
                "expires_at": expires_at.isoformat(),
            },
        )

        # Return 302 redirect
        return RedirectResponse(url=oauth_url, status_code=302)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            "Unexpected error in OAuth initiate",
            extra={"error_id": error_id, "error": str(e)},
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "error_id": error_id},
        )
