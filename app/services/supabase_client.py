"""Supabase client for interacting with the PostgREST API."""

import httpx
from datetime import datetime

from app.core.config import settings


class SupabaseClient:
    """Thin async client for Supabase PostgREST API using httpx."""

    def __init__(self):
        if not settings.SUPABASE_URL:
            raise ValueError("SUPABASE_URL must be set")
        if not settings.SUPABASE_SERVICE_ROLE_KEY:
            raise ValueError("SUPABASE_SERVICE_ROLE_KEY must be set")

        self.base_url = settings.SUPABASE_URL.rstrip("/")
        self.service_role_key = settings.SUPABASE_SERVICE_ROLE_KEY
        self.headers = {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
            "Content-Type": "application/json",
            "Prefer": "return=minimal",
        }

    async def insert_oauth_state_nonce(
        self,
        nonce: str,
        client_id: str,
        expires_at: datetime,
    ) -> None:
        """Insert a row into oauth_state_nonces table.

        Args:
            nonce: The CSRF nonce value
            client_id: The client UUID
            expires_at: When this nonce expires

        Raises:
            httpx.HTTPStatusError: If the request fails
        """
        url = f"{self.base_url}/rest/v1/oauth_state_nonces"
        payload = {
            "nonce": nonce,
            "client_id": client_id,
            "expires_at": expires_at.isoformat(),
        }

        async with httpx.AsyncClient() as client:
            response = await client.post(url, json=payload, headers=self.headers)

            if response.status_code not in (200, 201):
                error_body = response.text
                raise httpx.HTTPStatusError(
                    f"Failed to insert oauth_state_nonce: {error_body}",
                    request=response.request,
                    response=response,
                )


# Singleton instance
supabase_client = SupabaseClient()
