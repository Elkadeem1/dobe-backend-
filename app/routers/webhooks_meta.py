"""Meta webhook receiver endpoints.

The receiver does exactly three things (Rule #5 / docs/04 §4.6): verify the
signature, stage the raw payload into webhook_events, return 200. No Graph API
calls, no enrichment, no LLM — all processing happens downstream in n8n.
"""

import hmac
import json
import logging
import uuid

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from app.core.config import settings
from app.services.supabase_client import supabase_client
from app.services.webhook_signature import verify_webhook_signature

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks")

# Meta's top-level "object" field → our platform_type enum value
_PLATFORM_BY_OBJECT = {
    "page": "facebook",
    "instagram": "instagram",
}


@router.get("/meta")
async def verify_meta_webhook(
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
):
    """Meta webhook verification challenge (docs/04 §3.2).

    Meta calls this once when the callback URL is registered. On success the
    raw hub.challenge value is echoed back as plain text (Meta requires the
    bare string, not JSON).

    Raises:
        HTTPException: 403 if mode or verify token don't match
    """
    error_id = str(uuid.uuid4())

    if hub_mode != "subscribe":
        logger.warning(
            "Webhook verification failed: hub.mode is not 'subscribe'",
            extra={"error_id": error_id, "hub_mode": hub_mode},
        )
        raise HTTPException(
            status_code=403,
            detail={"error": "forbidden", "error_id": error_id},
        )

    if not settings.META_WEBHOOK_VERIFY_TOKEN:
        logger.error(
            "META_WEBHOOK_VERIFY_TOKEN not configured",
            extra={"error_id": error_id},
        )
        raise HTTPException(
            status_code=403,
            detail={"error": "forbidden", "error_id": error_id},
        )

    if not hub_verify_token or not hmac.compare_digest(
        hub_verify_token.encode("utf-8"),
        settings.META_WEBHOOK_VERIFY_TOKEN.encode("utf-8"),
    ):
        logger.warning(
            "Webhook verification failed: verify token mismatch",
            extra={"error_id": error_id},
        )
        raise HTTPException(
            status_code=403,
            detail={"error": "forbidden", "error_id": error_id},
        )

    return PlainTextResponse(hub_challenge or "")


@router.post("/meta")
async def receive_meta_webhook(request: Request):
    """Receive a Meta webhook event (docs/04 §4).

    Order matters: raw body is read BEFORE any JSON parsing because the
    signature is computed over raw bytes (§4.2). On signature failure nothing
    is stored. On insert failure we return 500 so Meta retries — better than
    silently dropping the event.

    Raises:
        HTTPException: 403 on signature failure, 400 on malformed JSON,
            500 if staging the event fails
    """
    error_id = str(uuid.uuid4())

    raw_body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256")

    if not settings.META_APP_SECRET:
        logger.error(
            "META_APP_SECRET not configured",
            extra={"error_id": error_id},
        )
        raise HTTPException(
            status_code=403,
            detail={"error": "forbidden", "error_id": error_id},
        )

    if not verify_webhook_signature(raw_body, signature, settings.META_APP_SECRET):
        logger.warning(
            "Webhook signature verification failed",
            extra={"error_id": error_id},
        )
        raise HTTPException(
            status_code=403,
            detail={"error": "forbidden", "error_id": error_id},
        )

    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        logger.warning(
            "Webhook body is not valid JSON despite valid signature",
            extra={"error_id": error_id},
        )
        raise HTTPException(
            status_code=400,
            detail={"error": "bad_request", "error_id": error_id},
        )

    object_type = payload.get("object") if isinstance(payload, dict) else None
    platform = _PLATFORM_BY_OBJECT.get(object_type)
    if platform is None:
        # Ack with 200 so Meta stops retrying, but don't store garbage.
        logger.warning(
            "Unknown webhook object type, skipping insert",
            extra={"error_id": error_id, "object_type": object_type},
        )
        return {"status": "received"}

    try:
        await supabase_client.insert_webhook_event(platform, payload, signature)
    except Exception as exc:
        logger.error(
            "Failed to stage webhook event",
            extra={"error_id": error_id, "error": str(exc)},
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "error_id": error_id},
        )

    return {"status": "received"}
