"""Tests for SupabaseClient.insert_webhook_event.

All network access is mocked (patch httpx.AsyncClient, same pattern as
test_jwt.py) — no real Supabase calls.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.services.supabase_client import SupabaseClient

TEST_SUPABASE_URL = "https://test-project.supabase.co"
TEST_SERVICE_ROLE_KEY = "test-service-role-key"


def _run(coro):
    return asyncio.run(coro)


def _make_client() -> SupabaseClient:
    """Build a SupabaseClient against fake settings (no env dependency)."""
    with patch("app.services.supabase_client.settings") as mock_settings:
        mock_settings.SUPABASE_URL = TEST_SUPABASE_URL
        mock_settings.SUPABASE_SERVICE_ROLE_KEY = TEST_SERVICE_ROLE_KEY
        return SupabaseClient()


def _mock_async_client(mock_response) -> AsyncMock:
    """Mock httpx.AsyncClient as an async context manager returning mock_response."""
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = None
    mock_client.post = AsyncMock(return_value=mock_response)
    return mock_client


def test_insert_webhook_event_happy_path():
    """Correct URL, service-role headers, and exact JSON body; Arabic survives."""
    supabase = _make_client()
    payload = {"object": "page", "entry": [{"message": "المنتج ممتاز"}]}
    mock_response = MagicMock(status_code=201)

    with patch("app.services.supabase_client.httpx.AsyncClient") as mock_client_cls:
        mock_client = _mock_async_client(mock_response)
        mock_client_cls.return_value = mock_client

        _run(supabase.insert_webhook_event("facebook", payload, "sha256=abc123"))

    mock_client.post.assert_awaited_once()
    args, kwargs = mock_client.post.call_args
    assert args[0] == f"{TEST_SUPABASE_URL}/rest/v1/webhook_events"
    assert kwargs["json"] == {
        "platform": "facebook",
        "payload": {"object": "page", "entry": [{"message": "المنتج ممتاز"}]},
        "signature": "sha256=abc123",
    }
    headers = kwargs["headers"]
    assert headers["apikey"] == TEST_SERVICE_ROLE_KEY
    assert headers["Authorization"] == f"Bearer {TEST_SERVICE_ROLE_KEY}"
    assert headers["Prefer"] == "return=minimal"


def test_insert_webhook_event_null_signature():
    """signature=None is sent explicitly as null, not omitted."""
    supabase = _make_client()
    mock_response = MagicMock(status_code=201)

    with patch("app.services.supabase_client.httpx.AsyncClient") as mock_client_cls:
        mock_client = _mock_async_client(mock_response)
        mock_client_cls.return_value = mock_client

        _run(supabase.insert_webhook_event("instagram", {"object": "instagram"}, None))

    _, kwargs = mock_client.post.call_args
    assert "signature" in kwargs["json"]
    assert kwargs["json"]["signature"] is None


def test_insert_webhook_event_non_2xx_raises():
    """A non-2xx response raises httpx.HTTPStatusError (file convention)."""
    supabase = _make_client()
    mock_response = MagicMock(status_code=500)
    mock_response.text = "internal error"
    mock_response.request = MagicMock()

    with patch("app.services.supabase_client.httpx.AsyncClient") as mock_client_cls:
        mock_client_cls.return_value = _mock_async_client(mock_response)

        with pytest.raises(httpx.HTTPStatusError):
            _run(supabase.insert_webhook_event("facebook", {"object": "page"}, "sha256=x"))
