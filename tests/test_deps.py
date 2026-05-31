"""Tests for get_current_client_id FastAPI dependency."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.api.deps import get_current_client_id


TEST_SUB = "11111111-1111-1111-1111-111111111111"
TEST_CLIENT_ID = "22222222-2222-2222-2222-222222222222"
TEST_TOKEN = "test.jwt.token"


def _run(coro):
    return asyncio.run(coro)


def test_missing_authorization_header_returns_401():
    with pytest.raises(HTTPException) as exc:
        _run(get_current_client_id(authorization=None))
    assert exc.value.status_code == 401


def test_malformed_authorization_header_returns_401():
    with pytest.raises(HTTPException) as exc:
        _run(get_current_client_id(authorization="NotBearer something"))
    assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc:
        _run(get_current_client_id(authorization="Bearer"))
    assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc:
        _run(get_current_client_id(authorization="Bearer "))
    assert exc.value.status_code == 401


def test_valid_token_but_no_user_profile_returns_401():
    with patch("app.api.deps.verify_token", new=AsyncMock(return_value={"sub": TEST_SUB})), patch(
        "app.api.deps.supabase_client.get_client_id_for_user",
        new=AsyncMock(return_value=None),
    ):
        with pytest.raises(HTTPException) as exc:
            _run(get_current_client_id(authorization=f"Bearer {TEST_TOKEN}"))
        assert exc.value.status_code == 401


def test_valid_token_returns_client_id():
    with patch("app.api.deps.verify_token", new=AsyncMock(return_value={"sub": TEST_SUB})), patch(
        "app.api.deps.supabase_client.get_client_id_for_user",
        new=AsyncMock(return_value=TEST_CLIENT_ID),
    ) as mock_lookup:
        result = _run(get_current_client_id(authorization=f"Bearer {TEST_TOKEN}"))

    assert result == TEST_CLIENT_ID
    mock_lookup.assert_awaited_once_with(TEST_SUB)


def test_invalid_token_returns_401():
    from app.services.jwt_verifier import InvalidTokenError

    with patch(
        "app.api.deps.verify_token",
        new=AsyncMock(side_effect=InvalidTokenError("bad signature")),
    ):
        with pytest.raises(HTTPException) as exc:
            _run(get_current_client_id(authorization=f"Bearer {TEST_TOKEN}"))
        assert exc.value.status_code == 401


def test_token_payload_without_sub_returns_401():
    with patch("app.api.deps.verify_token", new=AsyncMock(return_value={"aud": "authenticated"})):
        with pytest.raises(HTTPException) as exc:
            _run(get_current_client_id(authorization=f"Bearer {TEST_TOKEN}"))
        assert exc.value.status_code == 401
