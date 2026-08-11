"""Tests for the FB comments Poller job (Task 4R.1).

All Supabase and Meta access is mocked at the poller-module level — no live
calls. Covers the envelope mapping (including the critical missing-`from`
case), multi-tenant attribution isolation (handoff §5.3/§6), per-account
failure containment, and last_synced_at bookkeeping.
"""

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, patch

from app.core.config import settings as poller_settings
from app.jobs.poller import build_comment_envelope, poll_fb_comments
from app.services.meta_client import MetaAPIError

PAGE_A = "111000111000111"
PAGE_B = "222000222000222"

ACCOUNT_A = {
    "id": "acc-a",
    "client_id": "client-a",
    "external_account_id": PAGE_A,
    "name": "Page A",
    "last_synced_at": None,
}
ACCOUNT_B = {
    "id": "acc-b",
    "client_id": "client-b",
    "external_account_id": PAGE_B,
    "name": "Page B",
    "last_synced_at": None,
}

CREATED_ISO = "2026-07-20T22:39:25+0000"
CREATED_UNIX = int(datetime.fromisoformat(CREATED_ISO).timestamp())


def _run(coro):
    return asyncio.run(coro)


def _post(page_id, pid, comments, created_time="2026-07-20T22:38:41+0000"):
    return {
        "id": f"{page_id}_{pid}",
        "message": "منشور",
        "created_time": created_time,
        "comments": comments,
    }


def _comment(cid, message, with_from=True, created_time=CREATED_ISO):
    c = {"id": cid, "message": message, "created_time": created_time}
    if with_from:
        c["from"] = {"id": "9" * 17, "name": "Test Commenter"}
    return c


def _feeds(feeds_by_page):
    """Build a fetch_page_feed side_effect keyed on page id (never order)."""

    async def fetch(page_token, page_id):
        return feeds_by_page[page_id]

    return fetch


# ---------- envelope mapping ----------


def test_envelope_with_from_populated():
    post = _post(PAGE_A, "p1", [])
    comment = _comment("c1", "Great product")

    envelope = build_comment_envelope(PAGE_A, post, comment, now_unix=1754300000)

    assert envelope["object"] == "page"
    entry = envelope["entry"][0]
    assert entry["id"] == PAGE_A
    assert entry["time"] == 1754300000
    change = entry["changes"][0]
    assert change["field"] == "feed"
    value = change["value"]
    assert value["item"] == "comment"
    assert value["verb"] == "add"
    assert value["comment_id"] == "c1"
    assert value["post_id"] == f"{PAGE_A}_p1"
    assert value["from"] == {"id": "9" * 17, "name": "Test Commenter"}
    assert value["message"] == "Great product"
    assert value["created_time"] == CREATED_UNIX
    assert isinstance(value["created_time"], int)


def test_envelope_without_from_key_maps_to_null():
    """The critical case (confirmed live 8/18): comment has NO `from` key at
    all → envelope carries "from": null, no crash, nothing fabricated."""
    post = _post(PAGE_A, "p1", [])
    comment = _comment("c2", "هل متاح عرض بيج تيستي ؟", with_from=False)

    envelope = build_comment_envelope(PAGE_A, post, comment, now_unix=1754300000)

    value = envelope["entry"][0]["changes"][0]["value"]
    assert "from" in value
    assert value["from"] is None
    # Arabic message preserved verbatim (Rule #15 — no normalization)
    assert value["message"] == "هل متاح عرض بيج تيستي ؟"


# ---------- job behavior ----------


def _run_job(accounts, feeds_by_page, vault_side_effect=None, margin=60):
    """Run poll_fb_comments with mocked supabase + meta; return the mocks.

    The watermark margin (Decision #033) is pinned explicitly so tests never
    depend on a local .env override of POLL_WATERMARK_MARGIN_SECONDS.
    """
    supabase = AsyncMock()
    supabase.list_active_platform_accounts.return_value = accounts
    if vault_side_effect is not None:
        supabase.get_vault_secret.side_effect = vault_side_effect
    else:
        supabase.get_vault_secret.return_value = "test-page-token"

    meta = AsyncMock()
    meta.fetch_page_feed.side_effect = _feeds(feeds_by_page)

    with patch("app.jobs.poller.supabase_client", supabase), patch(
        "app.jobs.poller.meta_client", meta
    ), patch.object(poller_settings, "POLL_WATERMARK_MARGIN_SECONDS", margin):
        _run(poll_fb_comments())

    return supabase, meta


def _inserted_envelopes(supabase):
    """Collect (platform, envelope, signature) triples from insert calls."""
    return [call.args for call in supabase.insert_webhook_event.await_args_list]


def test_one_insert_per_comment_with_correct_shape():
    feeds = {
        PAGE_A: [
            _post(PAGE_A, "p1", [_comment("c1", "أول"), _comment("c2", "ثاني", with_from=False)])
        ]
    }

    supabase, meta = _run_job([ACCOUNT_A], feeds)

    supabase.list_active_platform_accounts.assert_awaited_once_with("facebook")
    supabase.get_vault_secret.assert_awaited_once_with(f"platform_account_fb_{PAGE_A}")
    meta.fetch_page_feed.assert_awaited_once_with("test-page-token", PAGE_A)

    inserts = _inserted_envelopes(supabase)
    assert len(inserts) == 2
    for platform, envelope, signature in inserts:
        assert platform == "facebook"
        assert signature is None
        assert envelope["entry"][0]["id"] == PAGE_A
    # missing-from comment mapped to null in the actual inserted payload
    values = [e["entry"][0]["changes"][0]["value"] for _, e, _ in inserts]
    by_id = {v["comment_id"]: v for v in values}
    assert by_id["c1"]["from"] is not None
    assert by_id["c2"]["from"] is None
    assert by_id["c2"]["message"] == "ثاني"


def test_multi_tenant_attribution_is_isolated():
    """Two accounts in one run: every insert carries the page id of the
    account that owns the comment — B's comments never get A's id."""
    feeds = {
        PAGE_A: [_post(PAGE_A, "p1", [_comment("a-c1", "A one"), _comment("a-c2", "A two")])],
        PAGE_B: [_post(PAGE_B, "p9", [_comment("b-c1", "B one")])],
    }

    supabase, _meta = _run_job([ACCOUNT_A, ACCOUNT_B], feeds)

    inserts = _inserted_envelopes(supabase)
    assert len(inserts) == 3

    by_page = {}
    for _, envelope, _ in inserts:
        page_id = envelope["entry"][0]["id"]
        comment_id = envelope["entry"][0]["changes"][0]["value"]["comment_id"]
        by_page.setdefault(page_id, set()).add(comment_id)

    assert by_page[PAGE_A] == {"a-c1", "a-c2"}
    assert by_page[PAGE_B] == {"b-c1"}
    # tenant-desync regression guard: no cross-contamination in either direction
    assert "b-c1" not in by_page[PAGE_A]
    assert not by_page[PAGE_B] & {"a-c1", "a-c2"}


def test_vault_failure_on_one_account_does_not_block_the_other():
    """Account A's vault miss is contained; account B is fully processed."""

    async def vault(secret_name):
        if secret_name == f"platform_account_fb_{PAGE_A}":
            raise ValueError("secret not found")
        return "test-page-token"

    feeds = {PAGE_B: [_post(PAGE_B, "p9", [_comment("b-c1", "B one")])]}

    supabase, _meta = _run_job([ACCOUNT_A, ACCOUNT_B], feeds, vault_side_effect=vault)

    inserts = _inserted_envelopes(supabase)
    assert len(inserts) == 1
    assert inserts[0][1]["entry"][0]["id"] == PAGE_B

    supabase.update_last_synced_at.assert_awaited_once()
    assert supabase.update_last_synced_at.await_args.args[0] == "acc-b"


def test_meta_190_on_one_account_does_not_block_the_other():
    """A 190 (expired token) on account A propagates out of the fetch but is
    contained per-account; B still gets its inserts and sync update."""
    supabase = AsyncMock()
    supabase.list_active_platform_accounts.return_value = [ACCOUNT_A, ACCOUNT_B]
    supabase.get_vault_secret.return_value = "test-page-token"

    async def fetch(page_token, page_id):
        if page_id == PAGE_A:
            raise MetaAPIError(190, "Error validating access token", "invalid_token")
        return [_post(PAGE_B, "p9", [_comment("b-c1", "B one")])]

    meta = AsyncMock()
    meta.fetch_page_feed.side_effect = fetch

    with patch("app.jobs.poller.supabase_client", supabase), patch(
        "app.jobs.poller.meta_client", meta
    ):
        _run(poll_fb_comments())  # must not raise

    inserts = _inserted_envelopes(supabase)
    assert len(inserts) == 1
    assert inserts[0][1]["entry"][0]["id"] == PAGE_B
    supabase.update_last_synced_at.assert_awaited_once()
    assert supabase.update_last_synced_at.await_args.args[0] == "acc-b"


def test_last_synced_at_updated_once_per_successful_account():
    feeds = {
        PAGE_A: [_post(PAGE_A, "p1", [_comment("a-c1", "A one")])],
        PAGE_B: [_post(PAGE_B, "p9", [_comment("b-c1", "B one")])],
    }

    supabase, _meta = _run_job([ACCOUNT_A, ACCOUNT_B], feeds)

    assert supabase.update_last_synced_at.await_count == 2
    updated_ids = {c.args[0] for c in supabase.update_last_synced_at.await_args_list}
    assert updated_ids == {"acc-a", "acc-b"}


def test_no_accounts_is_a_quiet_no_op():
    supabase, meta = _run_job([], {})

    supabase.get_vault_secret.assert_not_awaited()
    supabase.insert_webhook_event.assert_not_awaited()
    supabase.update_last_synced_at.assert_not_awaited()
    meta.fetch_page_feed.assert_not_awaited()


# ---------- comment-level watermark filter (Decision #033) ----------

# Watermark 22:40:00 with the default 60s margin → cutoff 22:39:00. A comment
# is staged only if strictly newer than the cutoff.
WATERMARK = "2026-07-20T22:40:00+00:00"


def _account_a(last_synced_at):
    return {**ACCOUNT_A, "last_synced_at": last_synced_at}


def _staged_ids(supabase):
    return {
        e["entry"][0]["changes"][0]["value"]["comment_id"]
        for _, e, _ in _inserted_envelopes(supabase)
    }


def test_null_watermark_stages_everything_backfill():
    feeds = {
        PAGE_A: [
            _post(
                PAGE_A,
                "p1",
                [
                    _comment("c-old", "old", created_time="2020-01-01T00:00:00+0000"),
                    _comment("c-new", "new", created_time="2026-07-20T22:41:00+0000"),
                ],
            )
        ]
    }

    supabase, _meta = _run_job([_account_a(None)], feeds)

    assert _staged_ids(supabase) == {"c-old", "c-new"}


def test_watermark_skips_old_comments_and_stages_new_ones():
    feeds = {
        PAGE_A: [
            _post(
                PAGE_A,
                "p1",
                [
                    _comment("c-old", "old", created_time="2026-07-20T22:38:00+0000"),
                    _comment("c-cutoff", "at cutoff", created_time="2026-07-20T22:39:00+0000"),
                    _comment("c-new", "new", created_time="2026-07-20T22:41:00+0000"),
                ],
            )
        ]
    }

    supabase, _meta = _run_job([_account_a(WATERMARK)], feeds)

    # strictly newer than cutoff only: the old comment and the exact-cutoff
    # comment are never inserted at all
    assert _staged_ids(supabase) == {"c-new"}
    assert supabase.insert_webhook_event.await_count == 1


def test_margin_widens_the_window():
    """A comment OLDER than the watermark but NEWER than (watermark - margin)
    is staged — the margin genuinely widens the window; dedup absorbs it."""
    feeds = {
        PAGE_A: [
            _post(
                PAGE_A,
                "p1",
                [
                    _comment(
                        "c-in-margin", "in margin", created_time="2026-07-20T22:39:30+0000"
                    ),
                ],
            )
        ]
    }

    supabase, _meta = _run_job([_account_a(WATERMARK)], feeds)

    assert _staged_ids(supabase) == {"c-in-margin"}


def test_new_comment_on_old_post_is_still_staged():
    """#033's whole point — regression guard against the #032 `since` bug:
    the post is a year old, but its comment is newer than the watermark, so
    it MUST be staged (post created_time plays no role in the filter)."""
    feeds = {
        PAGE_A: [
            _post(
                PAGE_A,
                "p-ancient",
                [
                    _comment(
                        "c-fresh", "new on old post", created_time="2026-07-20T22:41:00+0000"
                    ),
                    _comment(
                        "c-stale", "old on old post", created_time="2025-07-20T00:00:00+0000"
                    ),
                ],
                created_time="2025-07-19T00:00:00+0000",
            )
        ]
    }

    supabase, _meta = _run_job([_account_a(WATERMARK)], feeds)

    assert _staged_ids(supabase) == {"c-fresh"}


def test_watermark_parses_microsecond_and_millisecond_precision():
    """Live rows have inconsistent fractional precision (µs on one account,
    ms on another) — both must parse and filter identically."""
    for wm in (
        "2026-07-20T22:40:00.123456+00:00",  # microseconds
        "2026-07-20T22:40:00.123+00:00",  # milliseconds
    ):
        feeds = {
            PAGE_A: [
                _post(
                    PAGE_A,
                    "p1",
                    [
                        _comment("c-old", "old", created_time="2026-07-20T22:38:00+0000"),
                        _comment("c-new", "new", created_time="2026-07-20T22:41:00+0000"),
                    ],
                )
            ]
        }

        supabase, _meta = _run_job([_account_a(wm)], feeds)

        assert _staged_ids(supabase) == {"c-new"}, f"watermark {wm}"


def test_each_account_filters_against_its_own_watermark():
    """Per-account independence (sibling of the multi-tenant isolation test):
    a 22:30 comment is OLD for account A (watermark 23:00) but NEW for
    account B (watermark 20:00) — B's comments must not be filtered by A's
    watermark, and vice versa."""
    account_a = {**ACCOUNT_A, "last_synced_at": "2026-07-20T23:00:00+00:00"}
    account_b = {**ACCOUNT_B, "last_synced_at": "2026-07-20T20:00:00+00:00"}

    feeds = {
        PAGE_A: [
            _post(
                PAGE_A,
                "p1",
                [
                    _comment("a-2230", "A at 22:30", created_time="2026-07-20T22:30:00+0000"),
                    _comment("a-2330", "A at 23:30", created_time="2026-07-20T23:30:00+0000"),
                ],
            )
        ],
        PAGE_B: [
            _post(
                PAGE_B,
                "p9",
                [
                    _comment("b-2230", "B at 22:30", created_time="2026-07-20T22:30:00+0000"),
                    _comment("b-1900", "B at 19:00", created_time="2026-07-20T19:00:00+0000"),
                ],
            )
        ],
    }

    supabase, _meta = _run_job([account_a, account_b], feeds)

    # A keeps only its post-23:00 comment; B keeps its 22:30 comment (which
    # A's watermark would have dropped) and loses only its pre-20:00 one.
    assert _staged_ids(supabase) == {"a-2330", "b-2230"}
    by_page = {}
    for _, envelope, _ in _inserted_envelopes(supabase):
        page_id = envelope["entry"][0]["id"]
        cid = envelope["entry"][0]["changes"][0]["value"]["comment_id"]
        by_page.setdefault(page_id, set()).add(cid)
    assert by_page == {PAGE_A: {"a-2330"}, PAGE_B: {"b-2230"}}
