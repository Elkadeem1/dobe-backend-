"""Meta OAuth endpoints."""

import logging
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import RedirectResponse

from app.core.config import settings
from app.services.oauth_state import InvalidStateError, sign_state, verify_state
from app.services.supabase_client import supabase_client
from app.services.meta_client import meta_client, MetaAPIError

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
        now = datetime.now(timezone.utc)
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


@router.get("/callback")
async def meta_oauth_callback(
    code: str = Query(None, description="Authorization code from Meta"),
    state: str = Query(None, description="Signed state token"),
    error: str = Query(None, description="Error code if user denied"),
    error_description: str = Query(None, description="Error description"),
):
    """Handle Meta OAuth 2.0 callback.

    This is the OAuth callback exception — it runs with service role privileges
    because it's a Meta-initiated callback (no user JWT present). The client_id
    is recovered from the verified state token.

    TODO: After Substep 2.4, /initiate will derive client_id from a verified JWT
    instead of a query param.

    Per docs/04-meta-api-contracts.md section 2.2:
    1. Verify state signature and expiration
    2. Look up nonce, reject if consumed or expired
    3. Confirm client_id match between nonce and state
    4. Mark nonce consumed
    5. Exchange code -> short-lived -> long-lived token
    6. List Pages and IG accounts
    7. Store tokens in Vault, upsert platform_accounts
    8. Create linked_accounts for FB+IG pairs
    9. Redirect to success/failure URL

    Args:
        code: Authorization code from Meta
        state: Signed state token
        error: Error code if user denied
        error_description: Error description

    Returns:
        302 redirect to OAUTH_SUCCESS_REDIRECT_URL or OAUTH_FAILURE_REDIRECT_URL
    """
    error_id = str(uuid.uuid4())

    try:
        # Validate required config
        if not settings.OAUTH_SUCCESS_REDIRECT_URL:
            logger.error(
                "OAUTH_SUCCESS_REDIRECT_URL not configured",
                extra={"error_id": error_id},
            )
            # Can't redirect to success/failure without the URLs, so return 500
            raise HTTPException(
                status_code=500,
                detail={"error": "configuration_error", "error_id": error_id},
            )
        if not settings.OAUTH_FAILURE_REDIRECT_URL:
            logger.error(
                "OAUTH_FAILURE_REDIRECT_URL not configured",
                extra={"error_id": error_id},
            )
            raise HTTPException(
                status_code=500,
                detail={"error": "configuration_error", "error_id": error_id},
            )

        # (a) If Meta returned an error (user denied), redirect to failure
        if error:
            logger.warning(
                "OAuth callback received error from Meta",
                extra={
                    "error_id": error_id,
                    "error": error,
                    "error_description": error_description,
                },
            )
            return RedirectResponse(
                url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
            )

        # Must have both code and state
        if not code or not state:
            logger.warning(
                "OAuth callback missing code or state",
                extra={"error_id": error_id, "has_code": bool(code), "has_state": bool(state)},
            )
            return RedirectResponse(
                url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
            )

        # (b) Verify state signature and expiration
        try:
            state_payload = verify_state(state)
        except InvalidStateError as e:
            logger.warning(
                "Invalid state token",
                extra={"error_id": error_id, "error": str(e)},
            )
            return RedirectResponse(
                url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
            )

        client_id = state_payload["client_id"]
        nonce = state_payload["nonce"]

        # (c) Look up the nonce row
        nonce_row = await supabase_client.get_oauth_state_nonce(nonce)
        if not nonce_row:
            logger.warning(
                "Nonce not found in database",
                extra={"error_id": error_id, "nonce": nonce},
            )
            return RedirectResponse(
                url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
            )

        # Check if already consumed
        if nonce_row["consumed_at"] is not None:
            logger.warning(
                "Nonce already consumed",
                extra={"error_id": error_id, "nonce": nonce, "consumed_at": nonce_row["consumed_at"]},
            )
            return RedirectResponse(
                url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
            )

        # Check if expired
        expires_at_str = nonce_row["expires_at"]
        # Handle both Z and +00:00 timezone suffixes
        if expires_at_str.endswith("Z"):
            expires_at_str = expires_at_str.replace("Z", "+00:00")
        expires_at = datetime.fromisoformat(expires_at_str)
        now = datetime.now(timezone.utc)
        if expires_at < now:
            logger.warning(
                "Nonce expired",
                extra={"error_id": error_id, "nonce": nonce, "expires_at": nonce_row["expires_at"]},
            )
            return RedirectResponse(
                url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
            )

        # (d) Confirm client_id match
        if nonce_row["client_id"] != client_id:
            logger.warning(
                "Client ID mismatch between nonce and state",
                extra={
                    "error_id": error_id,
                    "nonce_client_id": nonce_row["client_id"],
                    "state_client_id": client_id,
                },
            )
            return RedirectResponse(
                url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
            )

        # (e) Mark nonce consumed
        await supabase_client.mark_nonce_consumed(nonce)

        # (f) Exchange code -> short-lived -> long-lived token
        try:
            short_lived_response = await meta_client.exchange_code_for_token(code)
            short_lived_token = short_lived_response["access_token"]

            long_lived_response = await meta_client.exchange_for_long_lived(short_lived_token)
            long_lived_token = long_lived_response["access_token"]
            # expires_in is in seconds (typically ~5184000 for 60 days)
            user_token_expires_in = long_lived_response.get("expires_in")
        except MetaAPIError as e:
            logger.error(
                "Meta API error during token exchange",
                extra={"error_id": error_id, "error": str(e), "code": e.code},
                exc_info=True,
            )
            return RedirectResponse(
                url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
            )

        # (g) List Pages and IG accounts
        try:
            accounts = await meta_client.list_accounts(long_lived_token)
        except MetaAPIError as e:
            logger.error(
                "Meta API error listing accounts",
                extra={"error_id": error_id, "error": str(e), "code": e.code},
                exc_info=True,
            )
            return RedirectResponse(
                url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
            )

        # Parse scopes from settings
        scopes = settings.META_OAUTH_SCOPES.split(",") if settings.META_OAUTH_SCOPES else []

        # Process each Page
        for page in accounts:
            page_id = page["id"]
            page_name = page.get("name")
            page_token = page["access_token"]

            # Store Page token in Vault
            # Secret name must be stable and unique: use external_account_id
            vault_secret_name_fb = f"platform_account_fb_{page_id}"
            try:
                fb_secret_id = await supabase_client.create_vault_secret(
                    secret=page_token,
                    name=vault_secret_name_fb,
                    description=f"Meta Page access token for {page_name or page_id}",
                )
            except Exception as e:
                logger.error(
                    "Failed to store Page token in Vault",
                    extra={
                        "error_id": error_id,
                        "page_id": page_id,
                        "error": str(e),
                    },
                    exc_info=True,
                )
                return RedirectResponse(
                    url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
                )

            # Page tokens derived from long-lived user tokens are effectively
            # non-expiring, so token_expires_at is None
            try:
                fb_account_id = await supabase_client.upsert_platform_account(
                    client_id=uuid.UUID(client_id),
                    platform="facebook",
                    external_account_id=page_id,
                    name=page_name,
                    access_token_secret_id=fb_secret_id,
                    token_expires_at=None,  # Page tokens are non-expiring
                    scopes=scopes,
                )
            except Exception as e:
                logger.error(
                    "Failed to upsert Facebook platform_account",
                    extra={
                        "error_id": error_id,
                        "page_id": page_id,
                        "error": str(e),
                    },
                    exc_info=True,
                )
                return RedirectResponse(
                    url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
                )

            # If Page has a linked IG Business account
            ig_business_account = page.get("instagram_business_account")
            if ig_business_account:
                ig_id = ig_business_account["id"]
                ig_username = ig_business_account.get("username")

                # Store IG token in Vault (same Page token)
                vault_secret_name_ig = f"platform_account_ig_{ig_id}"
                try:
                    ig_secret_id = await supabase_client.create_vault_secret(
                        secret=page_token,  # IG uses the linked Page token
                        name=vault_secret_name_ig,
                        description=f"Meta IG access token for @{ig_username or ig_id}",
                    )
                except Exception as e:
                    logger.error(
                        "Failed to store IG token in Vault",
                        extra={
                            "error_id": error_id,
                            "ig_id": ig_id,
                            "error": str(e),
                        },
                        exc_info=True,
                    )
                    return RedirectResponse(
                        url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
                    )

                # Upsert IG platform_account
                try:
                    ig_account_id = await supabase_client.upsert_platform_account(
                        client_id=uuid.UUID(client_id),
                        platform="instagram",
                        external_account_id=ig_id,
                        name=ig_username,
                        access_token_secret_id=ig_secret_id,
                        token_expires_at=None,  # IG tokens are also non-expiring
                        scopes=scopes,
                    )
                except Exception as e:
                    logger.error(
                        "Failed to upsert Instagram platform_account",
                        extra={
                            "error_id": error_id,
                            "ig_id": ig_id,
                            "error": str(e),
                        },
                        exc_info=True,
                    )
                    return RedirectResponse(
                        url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
                    )

                # Create linked_accounts row
                try:
                    await supabase_client.create_linked_account(
                        client_id=uuid.UUID(client_id),
                        facebook_account_id=fb_account_id,
                        instagram_account_id=ig_account_id,
                    )
                except Exception as e:
                    logger.error(
                        "Failed to create linked_account",
                        extra={
                            "error_id": error_id,
                            "fb_account_id": str(fb_account_id),
                            "ig_account_id": str(ig_account_id),
                            "error": str(e),
                        },
                        exc_info=True,
                    )
                    # INTENTIONAL: Continue the flow even if linking fails.
                    # Both platform_accounts rows are already persisted independently,
                    # so the user has access to both FB and IG. The link can be
                    # recreated later (e.g., via a repair workflow or on next OAuth).
                    # Non-fatal because the core OAuth goal (account connection) succeeded.

        # (h) Success — redirect to frontend success URL
        logger.info(
            "OAuth callback successful",
            extra={
                "error_id": error_id,
                "client_id": client_id,
                "accounts_count": len(accounts),
            },
        )
        return RedirectResponse(
            url=settings.OAUTH_SUCCESS_REDIRECT_URL, status_code=302
        )

    except HTTPException:
        # Re-raise HTTP exceptions
        raise
    except Exception as e:
        # Catch-all for unexpected errors
        logger.error(
            "Unexpected error in OAuth callback",
            extra={"error_id": error_id, "error": str(e)},
            exc_info=True,
        )
        # Try to redirect to failure URL if we have it
        if settings.OAUTH_FAILURE_REDIRECT_URL:
            return RedirectResponse(
                url=settings.OAUTH_FAILURE_REDIRECT_URL, status_code=302
            )
        else:
            raise HTTPException(
                status_code=500,
                detail={"error": "internal_error", "error_id": error_id},
            )
