"""Tests for Meta OAuth callback endpoint.

These tests mock all external services (Meta, Supabase) and do NOT hit real APIs.
They verify the callback logic, including:
- State verification
- Nonce validation (consumed, expired, client_id match)
- Token exchange flow
- Vault storage
- Platform accounts creation
- Linked accounts for FB+IG pairs
- CRITICAL: Token plaintext never passed to upsert_platform_account
"""

import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.oauth_state import sign_state


# Test fixtures
TEST_CLIENT_ID = "550e8400-e29b-41d4-a716-446655440000"
TEST_NONCE = "test-nonce-12345"
TEST_CODE = "test-auth-code"
TEST_SHORT_LIVED_TOKEN = "EAAG_short_lived_token"
TEST_LONG_LIVED_TOKEN = "EAAG_long_lived_token"
TEST_PAGE_TOKEN = "EAAG_page_token"
TEST_PAGE_ID = "123456789"
TEST_PAGE_NAME = "Test Page"
TEST_IG_ID = "987654321"
TEST_IG_USERNAME = "testpage"
TEST_SIGNING_SECRET = "test-secret-for-callback"


@pytest.fixture
def client():
    """FastAPI test client."""
    return TestClient(app)


@pytest.fixture
def mock_settings():
    """Mock settings with required config."""
    with patch("app.routers.auth_meta.settings") as mock:
        mock.OAUTH_SUCCESS_REDIRECT_URL = "https://example.com/success"
        mock.OAUTH_FAILURE_REDIRECT_URL = "https://example.com/failure"
        mock.META_OAUTH_SCOPES = "pages_show_list,pages_read_engagement"
        yield mock


@pytest.fixture
def mock_state_secret():
    """Mock the OAuth state signing secret."""
    with patch("app.services.oauth_state.settings") as mock:
        mock.OAUTH_STATE_SIGNING_SECRET = TEST_SIGNING_SECRET
        yield mock


@pytest.fixture
def valid_state_token(mock_state_secret):
    """Generate a valid state token for testing."""
    exp = int(time.time()) + 600  # 10 minutes from now
    return sign_state(client_id=TEST_CLIENT_ID, nonce=TEST_NONCE, exp=exp)


@pytest.fixture
def expired_state_token(mock_state_secret):
    """Generate an expired state token for testing."""
    exp = int(time.time()) - 10  # 10 seconds ago
    return sign_state(client_id=TEST_CLIENT_ID, nonce=TEST_NONCE, exp=exp)


@pytest.fixture
def tampered_state_token(valid_state_token):
    """Generate a tampered state token (invalid signature)."""
    parts = valid_state_token.split(".")
    tampered_signature = parts[1][:-1] + ("X" if parts[1][-1] != "X" else "Y")
    return f"{parts[0]}.{tampered_signature}"


def test_callback_user_denied_error(client, mock_settings):
    """Test callback when user denies OAuth (Meta returns error param)."""
    response = client.get(
        "/auth/meta/callback",
        params={"error": "access_denied", "error_description": "User denied"},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/failure"


def test_callback_missing_code(client, mock_settings, valid_state_token):
    """Test callback with missing code parameter."""
    response = client.get(
        "/auth/meta/callback",
        params={"state": valid_state_token},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/failure"


def test_callback_missing_state(client, mock_settings):
    """Test callback with missing state parameter."""
    response = client.get(
        "/auth/meta/callback",
        params={"code": TEST_CODE},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/failure"


def test_callback_invalid_state_signature(
    client, mock_settings, tampered_state_token
):
    """Test callback with tampered state token (signature mismatch)."""
    response = client.get(
        "/auth/meta/callback",
        params={"code": TEST_CODE, "state": tampered_state_token},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/failure"


def test_callback_expired_state(client, mock_settings, expired_state_token):
    """Test callback with expired state token."""
    response = client.get(
        "/auth/meta/callback",
        params={"code": TEST_CODE, "state": expired_state_token},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/failure"


@patch("app.routers.auth_meta.supabase_client")
def test_callback_nonce_not_found(
    mock_supabase, client, mock_settings, valid_state_token
):
    """Test callback when nonce is not found in database."""
    mock_supabase.get_oauth_state_nonce = AsyncMock(return_value=None)

    response = client.get(
        "/auth/meta/callback",
        params={"code": TEST_CODE, "state": valid_state_token},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/failure"


@patch("app.routers.auth_meta.supabase_client")
def test_callback_nonce_already_consumed(
    mock_supabase, client, mock_settings, valid_state_token
):
    """Test callback when nonce is already consumed."""
    nonce_row = {
        "nonce": TEST_NONCE,
        "client_id": TEST_CLIENT_ID,
        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=600)).isoformat(),
        "consumed_at": datetime.now(timezone.utc).isoformat(),  # Already consumed
    }
    mock_supabase.get_oauth_state_nonce = AsyncMock(return_value=nonce_row)

    response = client.get(
        "/auth/meta/callback",
        params={"code": TEST_CODE, "state": valid_state_token},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/failure"


@patch("app.routers.auth_meta.supabase_client")
def test_callback_nonce_expired(
    mock_supabase, client, mock_settings, valid_state_token
):
    """Test callback when nonce is expired."""
    nonce_row = {
        "nonce": TEST_NONCE,
        "client_id": TEST_CLIENT_ID,
        "expires_at": (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat(),  # Expired
        "consumed_at": None,
    }
    mock_supabase.get_oauth_state_nonce = AsyncMock(return_value=nonce_row)

    response = client.get(
        "/auth/meta/callback",
        params={"code": TEST_CODE, "state": valid_state_token},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/failure"


@patch("app.routers.auth_meta.supabase_client")
def test_callback_client_id_mismatch(
    mock_supabase, client, mock_settings, valid_state_token
):
    """Test callback when client_id in nonce doesn't match state payload."""
    different_client_id = str(uuid4())
    nonce_row = {
        "nonce": TEST_NONCE,
        "client_id": different_client_id,  # Mismatch
        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=600)).isoformat(),
        "consumed_at": None,
    }
    mock_supabase.get_oauth_state_nonce = AsyncMock(return_value=nonce_row)

    response = client.get(
        "/auth/meta/callback",
        params={"code": TEST_CODE, "state": valid_state_token},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/failure"


@patch("app.routers.auth_meta.meta_client")
@patch("app.routers.auth_meta.supabase_client")
def test_callback_happy_path_fb_only(
    mock_supabase, mock_meta, client, mock_settings, valid_state_token
):
    """Test successful callback with Facebook Page only (no IG).

    CRITICAL: Verify that plaintext token is stored in Vault and only the
    secret_id is passed to upsert_platform_account.
    """
    # Mock nonce row (valid, not consumed, not expired)
    nonce_row = {
        "nonce": TEST_NONCE,
        "client_id": TEST_CLIENT_ID,
        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=600)).isoformat(),
        "consumed_at": None,
    }
    mock_supabase.get_oauth_state_nonce = AsyncMock(return_value=nonce_row)
    mock_supabase.mark_nonce_consumed = AsyncMock()

    # Mock Meta API calls
    mock_meta.exchange_code_for_token = AsyncMock(
        return_value={"access_token": TEST_SHORT_LIVED_TOKEN, "expires_in": 5184000}
    )
    mock_meta.exchange_for_long_lived = AsyncMock(
        return_value={"access_token": TEST_LONG_LIVED_TOKEN, "expires_in": 5184000}
    )
    mock_meta.list_accounts = AsyncMock(
        return_value=[
            {
                "id": TEST_PAGE_ID,
                "name": TEST_PAGE_NAME,
                "access_token": TEST_PAGE_TOKEN,
                # No instagram_business_account
            }
        ]
    )

    # Mock Vault and platform_account creation
    fb_secret_id = uuid4()
    mock_supabase.create_vault_secret = AsyncMock(return_value=fb_secret_id)
    fb_account_id = uuid4()
    mock_supabase.upsert_platform_account = AsyncMock(return_value=fb_account_id)
    mock_supabase.create_linked_account = AsyncMock()

    response = client.get(
        "/auth/meta/callback",
        params={"code": TEST_CODE, "state": valid_state_token},
        follow_redirects=False,
    )

    # Should redirect to success
    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/success"

    # Verify nonce was marked consumed
    mock_supabase.mark_nonce_consumed.assert_called_once_with(TEST_NONCE)

    # Verify token exchange happened
    mock_meta.exchange_code_for_token.assert_called_once_with(TEST_CODE)
    mock_meta.exchange_for_long_lived.assert_called_once_with(TEST_SHORT_LIVED_TOKEN)
    mock_meta.list_accounts.assert_called_once_with(TEST_LONG_LIVED_TOKEN)

    # CRITICAL: Verify plaintext token stored in Vault
    mock_supabase.create_vault_secret.assert_called_once()
    vault_call_args = mock_supabase.create_vault_secret.call_args
    assert vault_call_args[1]["secret"] == TEST_PAGE_TOKEN  # Plaintext
    assert vault_call_args[1]["name"] == f"platform_account_fb_{TEST_PAGE_ID}"

    # CRITICAL: Verify only secret_id passed to upsert_platform_account
    mock_supabase.upsert_platform_account.assert_called_once()
    upsert_call_args = mock_supabase.upsert_platform_account.call_args
    assert upsert_call_args[1]["client_id"] == UUID(TEST_CLIENT_ID)
    assert upsert_call_args[1]["platform"] == "facebook"
    assert upsert_call_args[1]["external_account_id"] == TEST_PAGE_ID
    assert upsert_call_args[1]["name"] == TEST_PAGE_NAME
    assert upsert_call_args[1]["access_token_secret_id"] == fb_secret_id
    # CRITICAL: Ensure plaintext token NOT in upsert call
    upsert_call_str = str(upsert_call_args)
    assert TEST_PAGE_TOKEN not in upsert_call_str

    # Verify NO linked_account created (FB only, no IG)
    mock_supabase.create_linked_account.assert_not_called()


@patch("app.routers.auth_meta.meta_client")
@patch("app.routers.auth_meta.supabase_client")
def test_callback_happy_path_fb_plus_ig(
    mock_supabase, mock_meta, client, mock_settings, valid_state_token
):
    """Test successful callback with Facebook Page + linked Instagram account.

    CRITICAL: Verify two platform_accounts rows created, one linked_accounts row,
    and plaintext token only in Vault calls.
    """
    # Mock nonce row
    nonce_row = {
        "nonce": TEST_NONCE,
        "client_id": TEST_CLIENT_ID,
        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=600)).isoformat(),
        "consumed_at": None,
    }
    mock_supabase.get_oauth_state_nonce = AsyncMock(return_value=nonce_row)
    mock_supabase.mark_nonce_consumed = AsyncMock()

    # Mock Meta API calls
    mock_meta.exchange_code_for_token = AsyncMock(
        return_value={"access_token": TEST_SHORT_LIVED_TOKEN, "expires_in": 5184000}
    )
    mock_meta.exchange_for_long_lived = AsyncMock(
        return_value={"access_token": TEST_LONG_LIVED_TOKEN, "expires_in": 5184000}
    )
    mock_meta.list_accounts = AsyncMock(
        return_value=[
            {
                "id": TEST_PAGE_ID,
                "name": TEST_PAGE_NAME,
                "access_token": TEST_PAGE_TOKEN,
                "instagram_business_account": {
                    "id": TEST_IG_ID,
                    "username": TEST_IG_USERNAME,
                },
            }
        ]
    )

    # Mock Vault and platform_account creation
    fb_secret_id = uuid4()
    ig_secret_id = uuid4()
    fb_account_id = uuid4()
    ig_account_id = uuid4()

    async def mock_create_vault_secret(secret, name, description):
        """Return different IDs based on the secret name."""
        if "fb_" in name:
            return fb_secret_id
        elif "ig_" in name:
            return ig_secret_id
        raise ValueError(f"Unexpected secret name: {name}")

    async def mock_upsert_platform_account(**kwargs):
        """Return different IDs based on platform."""
        if kwargs["platform"] == "facebook":
            return fb_account_id
        elif kwargs["platform"] == "instagram":
            return ig_account_id
        raise ValueError(f"Unexpected platform: {kwargs['platform']}")

    mock_supabase.create_vault_secret = AsyncMock(side_effect=mock_create_vault_secret)
    mock_supabase.upsert_platform_account = AsyncMock(
        side_effect=mock_upsert_platform_account
    )
    mock_supabase.create_linked_account = AsyncMock()

    response = client.get(
        "/auth/meta/callback",
        params={"code": TEST_CODE, "state": valid_state_token},
        follow_redirects=False,
    )

    # Should redirect to success
    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/success"

    # Verify two Vault secrets created (FB and IG)
    assert mock_supabase.create_vault_secret.call_count == 2
    vault_calls = mock_supabase.create_vault_secret.call_args_list

    # FB vault call
    fb_vault_call = vault_calls[0]
    assert fb_vault_call[1]["secret"] == TEST_PAGE_TOKEN
    assert fb_vault_call[1]["name"] == f"platform_account_fb_{TEST_PAGE_ID}"

    # IG vault call (same token)
    ig_vault_call = vault_calls[1]
    assert ig_vault_call[1]["secret"] == TEST_PAGE_TOKEN  # Same token as Page
    assert ig_vault_call[1]["name"] == f"platform_account_ig_{TEST_IG_ID}"

    # Verify two platform_accounts upserted (FB and IG)
    assert mock_supabase.upsert_platform_account.call_count == 2
    upsert_calls = mock_supabase.upsert_platform_account.call_args_list

    # FB upsert
    fb_upsert = upsert_calls[0]
    assert fb_upsert[1]["platform"] == "facebook"
    assert fb_upsert[1]["external_account_id"] == TEST_PAGE_ID
    assert fb_upsert[1]["access_token_secret_id"] == fb_secret_id
    # CRITICAL: No plaintext token
    assert TEST_PAGE_TOKEN not in str(fb_upsert)

    # IG upsert
    ig_upsert = upsert_calls[1]
    assert ig_upsert[1]["platform"] == "instagram"
    assert ig_upsert[1]["external_account_id"] == TEST_IG_ID
    assert ig_upsert[1]["access_token_secret_id"] == ig_secret_id
    # CRITICAL: No plaintext token
    assert TEST_PAGE_TOKEN not in str(ig_upsert)

    # Verify linked_account created
    mock_supabase.create_linked_account.assert_called_once_with(
        client_id=UUID(TEST_CLIENT_ID),
        facebook_account_id=fb_account_id,
        instagram_account_id=ig_account_id,
    )
