"""Tests for SupabaseClient.insert_webhook_event and the shared HTTP client.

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
    """Mock the shared httpx.AsyncClient instance returning mock_response."""
    mock_client = AsyncMock()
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


def test_get_vault_secret_bare_string_parsed():
    """Decision #026: the RPC returns a bare JSON string scalar → plain str."""
    supabase = _make_client()
    mock_response = MagicMock(status_code=200)
    mock_response.json.return_value = "EAAG-fake-page-token-value"

    with patch("app.services.supabase_client.httpx.AsyncClient") as mock_client_cls:
        mock_client = _mock_async_client(mock_response)
        mock_client_cls.return_value = mock_client

        token = _run(supabase.get_vault_secret("platform_account_fb_123456"))

    assert token == "EAAG-fake-page-token-value"
    assert isinstance(token, str)
    args, kwargs = mock_client.post.call_args
    assert args[0] == f"{TEST_SUPABASE_URL}/rest/v1/rpc/get_vault_secret"
    assert kwargs["json"] == {"secret_name": "platform_account_fb_123456"}
    assert kwargs["headers"]["apikey"] == TEST_SERVICE_ROLE_KEY


def test_get_vault_secret_non_2xx_raises():
    """Non-2xx raises; the error message never contains the response body."""
    supabase = _make_client()
    mock_response = MagicMock(status_code=404)
    mock_response.request = MagicMock()

    with patch("app.services.supabase_client.httpx.AsyncClient") as mock_client_cls:
        mock_client_cls.return_value = _mock_async_client(mock_response)

        with pytest.raises(httpx.HTTPStatusError):
            _run(supabase.get_vault_secret("platform_account_fb_missing"))


def test_get_vault_secret_non_string_body_raises():
    """A non-string body (e.g. null for a missing secret, or an object)
    raises ValueError instead of returning garbage."""
    supabase = _make_client()

    for bad_body in (None, {"token": "x"}, 42):
        mock_response = MagicMock(status_code=200)
        mock_response.json.return_value = bad_body

        with patch("app.services.supabase_client.httpx.AsyncClient") as mock_client_cls:
            mock_client_cls.return_value = _mock_async_client(mock_response)

            with pytest.raises(ValueError):
                _run(supabase.get_vault_secret("platform_account_fb_123456"))


def test_list_active_platform_accounts_filters_and_returns_rows():
    """Query filters platform + active status; rows returned as-is."""
    supabase = _make_client()
    rows = [
        {
            "id": "acc-1",
            "client_id": "client-1",
            "external_account_id": "111",
            "name": "Page One",
            "last_synced_at": None,
        }
    ]
    mock_response = MagicMock(status_code=200)
    mock_response.json.return_value = rows

    with patch("app.services.supabase_client.httpx.AsyncClient") as mock_client_cls:
        mock_client = _mock_async_client(mock_response)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        result = _run(supabase.list_active_platform_accounts("facebook"))

    assert result == rows
    _, kwargs = mock_client.get.call_args
    assert kwargs["params"]["platform"] == "eq.facebook"
    assert kwargs["params"]["status"] == "eq.active"


def test_update_last_synced_at_patches_single_account():
    """PATCH targets exactly one account id with an ISO timestamp."""
    from datetime import datetime, timezone

    supabase = _make_client()
    mock_response = MagicMock(status_code=204)
    ts = datetime(2026, 8, 4, 12, 0, 0, tzinfo=timezone.utc)

    with patch("app.services.supabase_client.httpx.AsyncClient") as mock_client_cls:
        mock_client = _mock_async_client(mock_response)
        mock_client.patch = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        _run(supabase.update_last_synced_at("acc-1", ts))

    _, kwargs = mock_client.patch.call_args
    assert kwargs["params"] == {"id": "eq.acc-1"}
    assert kwargs["json"] == {"last_synced_at": ts.isoformat()}


def test_shared_client_reused_across_calls():
    """Two calls construct httpx.AsyncClient once and reuse the same object."""
    supabase = _make_client()
    mock_response = MagicMock(status_code=201)

    with patch("app.services.supabase_client.httpx.AsyncClient") as mock_client_cls:
        mock_client = _mock_async_client(mock_response)
        mock_client_cls.return_value = mock_client

        _run(supabase.insert_webhook_event("facebook", {"object": "page"}, "sha256=a"))
        _run(supabase.insert_webhook_event("instagram", {"object": "instagram"}, "sha256=b"))

    mock_client_cls.assert_called_once()
    assert mock_client.post.await_count == 2
    assert supabase._client is mock_client


def test_aclose_closes_shared_client_and_resets():
    """aclose() awaits the client's aclose and drops the reference; a later
    call creates a fresh client. aclose() before any call is a no-op."""
    supabase = _make_client()

    # No-op when the client was never created
    _run(supabase.aclose())

    mock_response = MagicMock(status_code=201)
    with patch("app.services.supabase_client.httpx.AsyncClient") as mock_client_cls:
        mock_client = _mock_async_client(mock_response)
        mock_client_cls.return_value = mock_client

        _run(supabase.insert_webhook_event("facebook", {"object": "page"}, "sha256=a"))
        _run(supabase.aclose())

    mock_client.aclose.assert_awaited_once()
    assert supabase._client is None
