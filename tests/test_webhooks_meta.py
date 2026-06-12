"""Tests for the Meta webhook receiver router.

Uses a local test app containing ONLY this router (it isn't registered in
main.py until substep 3.4). Supabase is mocked; POST signatures are real
HMAC-SHA256 values computed in-test with the test app secret.
"""

import hashlib
import hmac
import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers.webhooks_meta import router

TEST_APP_SECRET = "test_app_secret_456"
TEST_VERIFY_TOKEN = "test_verify_token_789"
TEST_CHALLENGE = "challenge-string-1337"

WEBHOOK_PATH = "/webhooks/meta"


def _sig(body: bytes, secret: str = TEST_APP_SECRET) -> str:
    """Compute a valid X-Hub-Signature-256 header value for body."""
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


@pytest.fixture
def client():
    """Test app with only the webhooks router."""
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


@pytest.fixture
def mock_settings():
    """Patch router settings with test webhook secrets."""
    with patch("app.routers.webhooks_meta.settings") as mock:
        mock.META_APP_SECRET = TEST_APP_SECRET
        mock.META_WEBHOOK_VERIFY_TOKEN = TEST_VERIFY_TOKEN
        yield mock


@pytest.fixture
def mock_supabase():
    """Patch the supabase_client singleton used by the router."""
    with patch("app.routers.webhooks_meta.supabase_client") as mock:
        mock.insert_webhook_event = AsyncMock(return_value=None)
        yield mock


def _post(client, body: bytes, signature: str | None):
    headers = {"Content-Type": "application/json"}
    if signature is not None:
        headers["X-Hub-Signature-256"] = signature
    return client.post(WEBHOOK_PATH, content=body, headers=headers)


# --- GET /webhooks/meta (verification challenge) ---


def test_get_correct_mode_and_token(client, mock_settings):
    response = client.get(
        WEBHOOK_PATH,
        params={
            "hub.mode": "subscribe",
            "hub.challenge": TEST_CHALLENGE,
            "hub.verify_token": TEST_VERIFY_TOKEN,
        },
    )
    assert response.status_code == 200
    assert response.text == TEST_CHALLENGE
    assert response.headers["content-type"].startswith("text/plain")


def test_get_wrong_verify_token(client, mock_settings):
    response = client.get(
        WEBHOOK_PATH,
        params={
            "hub.mode": "subscribe",
            "hub.challenge": TEST_CHALLENGE,
            "hub.verify_token": "wrong-token",
        },
    )
    assert response.status_code == 403
    detail = response.json()["detail"]
    assert detail["error"] == "forbidden"
    assert detail["error_id"]


def test_get_wrong_mode(client, mock_settings):
    response = client.get(
        WEBHOOK_PATH,
        params={
            "hub.mode": "unsubscribe",
            "hub.challenge": TEST_CHALLENGE,
            "hub.verify_token": TEST_VERIFY_TOKEN,
        },
    )
    assert response.status_code == 403


def test_get_missing_params(client, mock_settings):
    response = client.get(WEBHOOK_PATH)
    assert response.status_code == 403


# --- POST /webhooks/meta (event reception) ---


def test_post_valid_signature_page(client, mock_settings, mock_supabase):
    payload = {"object": "page", "entry": [{"id": "123", "time": 1736953200}]}
    body = json.dumps(payload).encode("utf-8")
    signature = _sig(body)

    response = _post(client, body, signature)

    assert response.status_code == 200
    assert response.json() == {"status": "received"}
    mock_supabase.insert_webhook_event.assert_awaited_once_with(
        "facebook", payload, signature
    )


def test_post_valid_signature_instagram(client, mock_settings, mock_supabase):
    payload = {"object": "instagram", "entry": [{"id": "987", "time": 1736953200}]}
    body = json.dumps(payload).encode("utf-8")
    signature = _sig(body)

    response = _post(client, body, signature)

    assert response.status_code == 200
    mock_supabase.insert_webhook_event.assert_awaited_once_with(
        "instagram", payload, signature
    )


def test_post_invalid_signature(client, mock_settings, mock_supabase):
    body = json.dumps({"object": "page", "entry": []}).encode("utf-8")
    signature = _sig(body, secret="not_the_real_secret")

    response = _post(client, body, signature)

    assert response.status_code == 403
    detail = response.json()["detail"]
    assert detail["error"] == "forbidden"
    assert detail["error_id"]
    mock_supabase.insert_webhook_event.assert_not_awaited()


def test_post_missing_signature_header(client, mock_settings, mock_supabase):
    body = json.dumps({"object": "page", "entry": []}).encode("utf-8")

    response = _post(client, body, signature=None)

    assert response.status_code == 403
    mock_supabase.insert_webhook_event.assert_not_awaited()


def test_post_unknown_object_acked_but_not_stored(client, mock_settings, mock_supabase):
    body = json.dumps({"object": "user", "entry": []}).encode("utf-8")

    response = _post(client, body, _sig(body))

    assert response.status_code == 200
    assert response.json() == {"status": "received"}
    mock_supabase.insert_webhook_event.assert_not_awaited()


def test_post_malformed_json(client, mock_settings, mock_supabase):
    body = b'{"object": "page", "entry": ['  # truncated JSON, valid signature
    response = _post(client, body, _sig(body))

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["error"] == "bad_request"
    assert detail["error_id"]
    mock_supabase.insert_webhook_event.assert_not_awaited()


def test_post_insert_failure_returns_500(client, mock_settings, mock_supabase):
    mock_supabase.insert_webhook_event = AsyncMock(
        side_effect=httpx.HTTPStatusError(
            "insert failed", request=MagicMock(), response=MagicMock()
        )
    )
    body = json.dumps({"object": "page", "entry": []}).encode("utf-8")

    response = _post(client, body, _sig(body))

    assert response.status_code == 500
    detail = response.json()["detail"]
    assert detail["error"] == "internal_error"
    assert detail["error_id"]


def test_post_arabic_payload_survives(client, mock_settings, mock_supabase):
    payload = {
        "object": "instagram",
        "entry": [
            {
                "id": "987",
                "changes": [
                    {"field": "comments", "value": {"text": "المنتج ممتاز جداً 👍"}}
                ],
            }
        ],
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    signature = _sig(body)

    response = _post(client, body, signature)

    assert response.status_code == 200
    args, _ = mock_supabase.insert_webhook_event.call_args
    assert args[0] == "instagram"
    assert args[1] == payload  # exact dict, Arabic + emoji intact
    assert args[1]["entry"][0]["changes"][0]["value"]["text"] == "المنتج ممتاز جداً 👍"
    assert args[2] == signature
