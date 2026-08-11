"""FB comments Poller job (Task 4R.1 — Decisions #023, #030, #032, #033).

Temporary substitute for real-time Meta webhooks (Dev Mode limitation,
Decision #022). Fetches recent posts + comments from each active Facebook
Page and inserts one Meta-webhook-shaped envelope per comment into
webhook_events — the same staging table the live webhook receiver writes to.
Collection (4R.2) stays a blind consumer and never knows the source.

Multi-tenant by construction (handoff §6): every active facebook account is
processed through the identical code path, each account's work is isolated in
its own coroutine, and account/client context travels explicitly with each
mapped item — never recovered from iteration order (§5.3 desync warning).

Disabled — not rewritten — once the app goes Live with Advanced Access.
"""

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Union

from app.core.config import settings
from app.services.meta_client import meta_client
from app.services.supabase_client import supabase_client

logger = logging.getLogger(__name__)


def _aware_utc(value: Union[str, datetime, None]) -> Optional[datetime]:
    """Normalize a timestamp to an aware UTC datetime, or None for NULL.

    Handles both sides of the #033 comparison: Graph comment `created_time`
    (ISO-8601 with a +0000 offset) and the Postgres timestamptz watermark,
    whose live rows carry inconsistent fractional precision (µs on one, ms on
    another) — fromisoformat on 3.11+ accepts both, plus 'Z' and hh[:mm]
    offsets. A naive value is assumed UTC (timestamptz is always UTC on the
    wire), so the comparison is never naive-vs-aware.
    """
    if value is None:
        return None
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso_to_unix(iso_ts: str) -> int:
    """Convert a Graph API ISO-8601 timestamp (e.g. 2026-07-20T22:38:41+0000)
    to unix seconds, matching the real webhook envelope (§5.6)."""
    return int(datetime.fromisoformat(iso_ts).timestamp())


def build_comment_envelope(
    external_account_id: str,
    post: Dict[str, Any],
    comment: Dict[str, Any],
    now_unix: int,
) -> Dict[str, Any]:
    """Map one fetched comment to the Meta-webhook envelope shape (§5.6).

    external_account_id comes from the account being processed — the caller
    passes it explicitly per item so a comment can never be attributed to
    another tenant's page.

    A comment may have NO `from` key at all (confirmed live, 8/18 comments):
    map it to "from": null — never crash, never fabricate. The message text
    is preserved exactly as received (Rule #15 — no normalization).
    """
    return {
        "object": "page",
        "entry": [
            {
                "id": external_account_id,
                "time": now_unix,
                "changes": [
                    {
                        "field": "feed",
                        "value": {
                            "item": "comment",
                            "verb": "add",
                            "comment_id": comment["id"],
                            "post_id": post["id"],
                            "from": comment.get("from"),
                            "message": comment.get("message"),
                            "created_time": _iso_to_unix(comment["created_time"]),
                        },
                    }
                ],
            }
        ],
    }


async def _poll_account(account: Dict[str, Any]) -> None:
    """Poll one Facebook account end-to-end: token → feed → envelopes → insert.

    All context (client_id, platform_account id, external_account_id) is read
    from this account dict only — nothing shared with other accounts.

    Raises on any failure; the caller isolates and logs per account.
    """
    account_id: str = account["id"]
    client_id: Optional[str] = account.get("client_id")
    external_account_id: str = account["external_account_id"]

    log_ctx = {
        "job": "poll_fb_comments",
        "platform_account_id": account_id,
        "client_id": client_id,
        "external_account_id": external_account_id,
    }
    logger.info("Poller: account start", extra=log_ctx)

    # Decision #025: name-based Vault lookup, built from the external id
    secret_name = f"platform_account_fb_{external_account_id}"
    page_token = await supabase_client.get_vault_secret(secret_name)

    posts = await meta_client.fetch_page_feed(page_token, external_account_id)

    # Decision #033: last_synced_at is a COMMENT-level high-water mark. The
    # fetch above is untouched (no `since` — every recent post is still seen),
    # but a comment is only staged if strictly newer than the watermark minus
    # a clock-skew margin; dedup at upsert (#032) absorbs the small overlap.
    # NULL watermark → first run → stage everything (backfill).
    watermark = _aware_utc(account.get("last_synced_at"))
    cutoff: Optional[datetime] = None
    if watermark is not None:
        cutoff = watermark - timedelta(
            seconds=settings.POLL_WATERMARK_MARGIN_SECONDS
        )

    now_unix = int(datetime.now(timezone.utc).timestamp())
    fetched = staged = skipped = 0
    for post in posts:
        for comment in post.get("comments", []):
            fetched += 1
            if cutoff is not None and _aware_utc(comment["created_time"]) <= cutoff:
                skipped += 1
                continue
            envelope = build_comment_envelope(
                external_account_id, post, comment, now_unix
            )
            await supabase_client.insert_webhook_event("facebook", envelope, None)
            staged += 1

    # Written only after a successful account poll (#033) — becomes the next
    # cycle's watermark.
    await supabase_client.update_last_synced_at(
        account_id, datetime.now(timezone.utc)
    )

    logger.info(
        "Poller: account done",
        extra={
            **log_ctx,
            "posts": len(posts),
            "comments_fetched": fetched,
            "comments_staged": staged,
            "comments_skipped_watermark": skipped,
        },
    )


async def _poll_account_safe(account: Dict[str, Any]) -> None:
    """Run one account's poll, containing any failure to that account.

    One account's exception must never abort the others' processing or
    escape the job (Rule #11 logging: account id + error id + exception).
    """
    try:
        await _poll_account(account)
    except Exception as exc:
        error_id = str(uuid.uuid4())
        logger.error(
            "Poller: account failed",
            extra={
                "job": "poll_fb_comments",
                "platform_account_id": account.get("id"),
                "client_id": account.get("client_id"),
                "external_account_id": account.get("external_account_id"),
                "error_id": error_id,
                "error": str(exc),
            },
            exc_info=exc,
        )


async def poll_fb_comments() -> None:
    """Scheduled entry point: poll every active Facebook account.

    Accounts are discovered by condition (platform='facebook',
    status='active') — zero hardcoded ids (Decision #030, handoff §6) — and
    processed concurrently, each isolated via _poll_account_safe.
    """
    accounts = await supabase_client.list_active_platform_accounts("facebook")
    logger.info(
        "Poller: cycle start",
        extra={"job": "poll_fb_comments", "accounts": len(accounts)},
    )
    if not accounts:
        return

    await asyncio.gather(*(_poll_account_safe(account) for account in accounts))
