"""Tests for MetaClient.fetch_page_feed (Task 4R.1, Decision #032).

All network access is mocked — no live Graph API calls. Settings are faked
for the whole test body (construction AND call time) so no real env values
are used (Rule #1).
"""

import asyncio
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.meta_client import MetaAPIError, MetaClient

TEST_PAGE_ID = "111222333"
TEST_PAGE_TOKEN = "test-page-token"


def _run(coro):
    return asyncio.run(coro)


@contextmanager
def _client_with_responses(responses, posts_per_poll=25):
    """Yield (MetaClient, http_get_mock) with fake settings and a mocked
    httpx.AsyncClient whose get() returns the given responses in order."""
    with patch("app.services.meta_client.settings") as mock_settings:
        mock_settings.META_APP_ID = "test-app-id"
        mock_settings.META_APP_SECRET = "test-app-secret"
        mock_settings.META_OAUTH_REDIRECT_URI = "https://test.example/callback"
        mock_settings.META_GRAPH_API_VERSION = "v23.0"
        mock_settings.POSTS_PER_POLL = posts_per_poll

        meta = MetaClient()

        with patch("app.services.meta_client.httpx.AsyncClient") as mock_client_cls:
            http_mock = AsyncMock()
            http_mock.get = AsyncMock(side_effect=responses)
            mock_client_cls.return_value.__aenter__.return_value = http_mock
            yield meta, http_mock


def _response(body, status_code=200):
    mock = MagicMock(status_code=status_code)
    mock.json.return_value = body
    return mock


def _comment(cid, message, with_from=True):
    c = {"id": cid, "message": message, "created_time": "2026-07-20T22:39:25+0000"}
    if with_from:
        c["from"] = {"id": "9" * 17, "name": "Test Commenter"}
    return c


def test_fetch_page_feed_flat_structure_single_page():
    """One feed page, no pagination: posts come back flat, comments as a
    plain list, and a comment with no `from` key stays without one."""
    feed = {
        "data": [
            {
                "id": f"{TEST_PAGE_ID}_p1",
                "message": "منشور تجريبي",
                "created_time": "2026-07-20T22:38:41+0000",
                "comments": {
                    "data": [
                        _comment("c1", "تعليق أول"),
                        _comment("c2", "no from here", with_from=False),
                    ],
                    "paging": {"cursors": {"before": "b", "after": "a"}},
                },
            },
            {
                "id": f"{TEST_PAGE_ID}_p2",
                "created_time": "2026-07-19T10:00:00+0000",
                # no comments key at all (post with zero comments)
            },
        ],
        "paging": {"cursors": {"before": "b", "after": "a"}},
    }

    with _client_with_responses([_response(feed)]) as (meta, http_mock):
        posts = _run(meta.fetch_page_feed(TEST_PAGE_TOKEN, TEST_PAGE_ID))

    assert len(posts) == 2
    assert posts[0]["id"] == f"{TEST_PAGE_ID}_p1"
    assert isinstance(posts[0]["comments"], list)
    assert [c["id"] for c in posts[0]["comments"]] == ["c1", "c2"]
    assert "from" in posts[0]["comments"][0]
    assert "from" not in posts[0]["comments"][1]
    assert posts[1]["comments"] == []

    # First call hits /feed with the right params
    args, kwargs = http_mock.get.call_args_list[0]
    assert args[0] == f"https://graph.facebook.com/v23.0/{TEST_PAGE_ID}/feed"
    assert kwargs["params"]["access_token"] == TEST_PAGE_TOKEN
    assert kwargs["params"]["limit"] == 25
    assert "comments{id,from{id,name},message,created_time}" in kwargs["params"]["fields"]


def test_fetch_page_feed_follows_nested_comment_pagination():
    """Inner comments.paging.next is followed until exhausted; all pages of
    comments end up merged on the post."""
    comments_next_url = "https://graph.facebook.com/v23.0/p1/comments?after=cur1"
    feed = {
        "data": [
            {
                "id": f"{TEST_PAGE_ID}_p1",
                "created_time": "2026-07-20T22:38:41+0000",
                "comments": {
                    "data": [_comment("c1", "page one")],
                    "paging": {"cursors": {"after": "cur1"}, "next": comments_next_url},
                },
            }
        ],
        "paging": {"cursors": {}},
    }
    comments_page2 = {
        "data": [_comment("c2", "page two"), _comment("c3", "page two b")],
        "paging": {"cursors": {}},
    }

    with _client_with_responses([_response(feed), _response(comments_page2)]) as (
        meta,
        http_mock,
    ):
        posts = _run(meta.fetch_page_feed(TEST_PAGE_TOKEN, TEST_PAGE_ID))

    assert [c["id"] for c in posts[0]["comments"]] == ["c1", "c2", "c3"]
    # Second HTTP call was the nested comments next URL, verbatim
    args, _ = http_mock.get.call_args_list[1]
    assert args[0] == comments_next_url


def test_fetch_page_feed_follows_post_pagination_up_to_cap():
    """paging.next for POSTS is followed, but the total is capped at
    POSTS_PER_POLL — the third post on page two is dropped."""
    feed_next_url = f"https://graph.facebook.com/v23.0/{TEST_PAGE_ID}/feed?after=x"

    def post(pid):
        return {
            "id": f"{TEST_PAGE_ID}_{pid}",
            "created_time": "2026-07-20T22:38:41+0000",
            "comments": {"data": [], "paging": {"cursors": {}}},
        }

    page1 = {
        "data": [post("p1"), post("p2")],
        "paging": {"cursors": {"after": "x"}, "next": feed_next_url},
    }
    page2 = {
        "data": [post("p3"), post("p4")],
        "paging": {"cursors": {}},
    }

    with _client_with_responses([_response(page1), _response(page2)], posts_per_poll=3) as (
        meta,
        http_mock,
    ):
        posts = _run(meta.fetch_page_feed(TEST_PAGE_TOKEN, TEST_PAGE_ID))

    assert [p["id"] for p in posts] == [
        f"{TEST_PAGE_ID}_p1",
        f"{TEST_PAGE_ID}_p2",
        f"{TEST_PAGE_ID}_p3",
    ]
    args, _ = http_mock.get.call_args_list[1]
    assert args[0] == feed_next_url


def test_fetch_page_feed_error_190_raises():
    """A code-190 (invalid/expired token) error raises MetaAPIError and is
    never swallowed — the poller must be able to see it."""
    error_body = {
        "error": {
            "message": "Error validating access token",
            "type": "OAuthException",
            "code": 190,
        }
    }

    with _client_with_responses([_response(error_body, status_code=400)]) as (
        meta,
        _http_mock,
    ):
        with pytest.raises(MetaAPIError) as exc_info:
            _run(meta.fetch_page_feed(TEST_PAGE_TOKEN, TEST_PAGE_ID))

    assert exc_info.value.code == 190
    assert exc_info.value.error_type == "invalid_token"
