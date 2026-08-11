"""Supabase client for interacting with the PostgREST API."""

import httpx
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from uuid import UUID

from app.core.config import settings


class SupabaseClient:
    """Thin async client for Supabase PostgREST API using httpx.

    All methods share one pooled httpx.AsyncClient, created lazily on first
    use and closed via aclose() in the app lifespan shutdown.
    """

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
        self._client: Optional[httpx.AsyncClient] = None

    def _get_client(self) -> httpx.AsyncClient:
        """Return the shared AsyncClient, creating it on first use."""
        if self._client is None:
            self._client = httpx.AsyncClient()
        return self._client

    async def aclose(self) -> None:
        """Close the shared AsyncClient. Safe to call when never used."""
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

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

        response = await self._get_client().post(url, json=payload, headers=self.headers)

        if response.status_code not in (200, 201):
            error_body = response.text
            raise httpx.HTTPStatusError(
                f"Failed to insert oauth_state_nonce: {error_body}",
                request=response.request,
                response=response,
            )

    async def get_oauth_state_nonce(self, nonce: str) -> Optional[Dict[str, Any]]:
        """Get an oauth_state_nonce row by nonce.

        Args:
            nonce: The nonce value to look up

        Returns:
            The nonce row as a dict, or None if not found

        Raises:
            httpx.HTTPStatusError: If the request fails
        """
        url = f"{self.base_url}/rest/v1/oauth_state_nonces"
        params = {"nonce": f"eq.{nonce}", "select": "*"}

        response = await self._get_client().get(url, params=params, headers=self.headers)

        if response.status_code != 200:
            error_body = response.text
            raise httpx.HTTPStatusError(
                f"Failed to get oauth_state_nonce: {error_body}",
                request=response.request,
                response=response,
            )

        rows = response.json()
        return rows[0] if rows else None

    async def mark_nonce_consumed(self, nonce: str) -> None:
        """Mark an oauth_state_nonce as consumed by setting consumed_at to now().

        Args:
            nonce: The nonce value to mark consumed

        Raises:
            httpx.HTTPStatusError: If the request fails
        """
        url = f"{self.base_url}/rest/v1/oauth_state_nonces"
        params = {"nonce": f"eq.{nonce}"}
        payload = {"consumed_at": datetime.now(timezone.utc).isoformat()}

        response = await self._get_client().patch(
            url, params=params, json=payload, headers=self.headers
        )

        if response.status_code not in (200, 204):
            error_body = response.text
            raise httpx.HTTPStatusError(
                f"Failed to mark nonce consumed: {error_body}",
                request=response.request,
                response=response,
            )

    async def create_vault_secret(
        self, secret: str, name: str, description: str
    ) -> UUID:
        """Create a secret in Supabase Vault via the public.create_vault_secret RPC.

        Args:
            secret: The secret plaintext to store
            name: The secret name (must be unique)
            description: Human-readable description

        Returns:
            The UUID of the created secret

        Raises:
            httpx.HTTPStatusError: If the request fails
        """
        url = f"{self.base_url}/rest/v1/rpc/create_vault_secret"
        payload = {"secret": secret, "name": name, "description": description}

        response = await self._get_client().post(url, json=payload, headers=self.headers)

        if response.status_code != 200:
            error_body = response.text
            raise httpx.HTTPStatusError(
                f"Failed to create vault secret: {error_body}",
                request=response.request,
                response=response,
            )

        secret_id = response.json()
        return UUID(secret_id)

    async def upsert_platform_account(
        self,
        client_id: UUID,
        platform: str,
        external_account_id: str,
        name: Optional[str],
        access_token_secret_id: UUID,
        token_expires_at: Optional[datetime],
        scopes: list[str],
    ) -> UUID:
        """Upsert a platform_accounts row.

        Uses the UNIQUE(platform, external_account_id) constraint for conflict
        handling: on conflict, updates the existing row instead of inserting.

        Args:
            client_id: The client UUID
            platform: 'facebook' or 'instagram'
            external_account_id: The Meta page/account ID
            name: The account name (nullable)
            access_token_secret_id: UUID of the Vault secret holding the token
            token_expires_at: When the token expires (nullable for non-expiring)
            scopes: List of granted scopes

        Returns:
            The UUID of the upserted row

        Raises:
            httpx.HTTPStatusError: If the request fails
        """
        url = f"{self.base_url}/rest/v1/platform_accounts"
        payload = {
            "client_id": str(client_id),
            "platform": platform,
            "external_account_id": external_account_id,
            "name": name,
            "access_token_secret_id": str(access_token_secret_id),
            "token_expires_at": token_expires_at.isoformat() if token_expires_at else None,
            "scopes": scopes,
            "status": "active",
            "last_synced_at": datetime.now(timezone.utc).isoformat(),
        }

        # Use Prefer: resolution=merge-duplicates for upsert
        headers = self.headers.copy()
        headers["Prefer"] = "resolution=merge-duplicates,return=representation"

        response = await self._get_client().post(url, json=payload, headers=headers)

        if response.status_code not in (200, 201):
            error_body = response.text
            raise httpx.HTTPStatusError(
                f"Failed to upsert platform_account: {error_body}",
                request=response.request,
                response=response,
            )

        row = response.json()
        # Response is a list when using return=representation
        if isinstance(row, list):
            row = row[0]
        return UUID(row["id"])

    async def insert_webhook_event(
        self,
        platform: str,
        payload: dict,
        signature: str | None,
    ) -> None:
        """Insert a raw webhook event into the webhook_events table.

        Only platform, payload, and signature are sent. id and received_at
        take their DB defaults; platform_account_id and client_id stay NULL —
        they are resolved downstream (the receiver stays dumb, Rule #5).

        Args:
            platform: 'facebook' or 'instagram'
            payload: The raw webhook payload (stored as jsonb)
            signature: The X-Hub-Signature-256 header value, if present

        Raises:
            httpx.HTTPStatusError: If the request fails
        """
        url = f"{self.base_url}/rest/v1/webhook_events"
        body = {
            "platform": platform,
            "payload": payload,
            "signature": signature,
        }

        response = await self._get_client().post(url, json=body, headers=self.headers)

        if response.status_code not in (200, 201):
            error_body = response.text
            raise httpx.HTTPStatusError(
                f"Failed to insert webhook_event: {error_body}",
                request=response.request,
                response=response,
            )

    async def get_vault_secret(self, secret_name: str) -> str:
        """Read a secret from Supabase Vault via the public.get_vault_secret RPC.

        Per Decision #026 the RPC takes the secret NAME (text) and returns a
        BARE JSON string scalar (the secret value), not an object.

        The secret value is never logged and never included in error messages.

        Args:
            secret_name: The Vault secret name (Decision #025 convention:
                platform_account_<platform>_<external_account_id>)

        Returns:
            The secret plaintext

        Raises:
            httpx.HTTPStatusError: If the request fails
            ValueError: If the response body is not a JSON string
        """
        url = f"{self.base_url}/rest/v1/rpc/get_vault_secret"
        payload = {"secret_name": secret_name}

        response = await self._get_client().post(url, json=payload, headers=self.headers)

        if response.status_code != 200:
            raise httpx.HTTPStatusError(
                f"Failed to get vault secret '{secret_name}': "
                f"HTTP {response.status_code}",
                request=response.request,
                response=response,
            )

        secret = response.json()
        if not isinstance(secret, str):
            raise ValueError(
                f"get_vault_secret returned a non-string body for "
                f"'{secret_name}' (got {type(secret).__name__})"
            )
        return secret

    async def list_active_platform_accounts(self, platform: str) -> list[Dict[str, Any]]:
        """List all active platform_accounts rows for a platform.

        Multi-tenant by construction (handoff §6): returns every row matching
        the condition — never a specific account.

        Args:
            platform: 'facebook' or 'instagram'

        Returns:
            List of dicts with id, client_id, external_account_id, name,
            last_synced_at

        Raises:
            httpx.HTTPStatusError: If the request fails
        """
        url = f"{self.base_url}/rest/v1/platform_accounts"
        params = {
            "platform": f"eq.{platform}",
            "status": "eq.active",
            "select": "id,client_id,external_account_id,name,last_synced_at",
        }

        response = await self._get_client().get(url, params=params, headers=self.headers)

        if response.status_code != 200:
            error_body = response.text
            raise httpx.HTTPStatusError(
                f"Failed to list platform_accounts: {error_body}",
                request=response.request,
                response=response,
            )

        return response.json()

    async def update_last_synced_at(self, account_id: str, ts: datetime) -> None:
        """Set platform_accounts.last_synced_at for one account.

        Observability only (Decision #032) — this timestamp is NOT used as a
        fetch filter.

        Args:
            account_id: The platform_accounts.id UUID
            ts: The poll completion time

        Raises:
            httpx.HTTPStatusError: If the request fails
        """
        url = f"{self.base_url}/rest/v1/platform_accounts"
        params = {"id": f"eq.{account_id}"}
        payload = {"last_synced_at": ts.isoformat()}

        response = await self._get_client().patch(
            url, params=params, json=payload, headers=self.headers
        )

        if response.status_code not in (200, 204):
            error_body = response.text
            raise httpx.HTTPStatusError(
                f"Failed to update last_synced_at: {error_body}",
                request=response.request,
                response=response,
            )

    async def get_client_id_for_user(self, user_id: str) -> Optional[str]:
        """Look up user_profiles.client_id for the given auth user id.

        Args:
            user_id: The Supabase auth user id (JWT `sub` claim).

        Returns:
            The client_id as a string, or None if no profile exists.
        """
        url = f"{self.base_url}/rest/v1/user_profiles"
        params = {"id": f"eq.{user_id}", "select": "client_id"}

        response = await self._get_client().get(url, params=params, headers=self.headers)

        if response.status_code != 200:
            error_body = response.text
            raise httpx.HTTPStatusError(
                f"Failed to get user_profile: {error_body}",
                request=response.request,
                response=response,
            )

        rows = response.json()
        if not rows:
            return None
        return rows[0].get("client_id")

    async def create_linked_account(
        self, client_id: UUID, facebook_account_id: UUID, instagram_account_id: UUID
    ) -> None:
        """Create a linked_accounts row linking a Facebook Page and Instagram account.

        Handles conflict on the UNIQUE(facebook_account_id, instagram_account_id)
        constraint gracefully by ignoring the error if the link already exists.

        Args:
            client_id: The client UUID
            facebook_account_id: The platform_accounts.id for the FB Page
            instagram_account_id: The platform_accounts.id for the IG account

        Raises:
            httpx.HTTPStatusError: If the request fails for reasons other than conflict
        """
        url = f"{self.base_url}/rest/v1/linked_accounts"
        payload = {
            "client_id": str(client_id),
            "facebook_account_id": str(facebook_account_id),
            "instagram_account_id": str(instagram_account_id),
        }

        headers = self.headers.copy()
        headers["Prefer"] = "resolution=ignore-duplicates,return=minimal"

        response = await self._get_client().post(url, json=payload, headers=headers)

        # 201 = created, 200 = duplicate ignored
        if response.status_code not in (200, 201):
            error_body = response.text
            raise httpx.HTTPStatusError(
                f"Failed to create linked_account: {error_body}",
                request=response.request,
                response=response,
            )


# Singleton instance
supabase_client = SupabaseClient()
