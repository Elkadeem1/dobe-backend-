"""Meta Graph API client for OAuth token exchange and account listing."""

import httpx
from typing import Any, Dict, List

from app.core.config import settings


class MetaAPIError(Exception):
    """Raised when Meta Graph API returns an error."""

    def __init__(self, code: int, message: str, error_type: str = "unknown"):
        self.code = code
        self.message = message
        self.error_type = error_type
        super().__init__(f"Meta API error {code} ({error_type}): {message}")


class MetaClient:
    """Async client for Meta Graph API using httpx."""

    def __init__(self):
        if not settings.META_APP_ID:
            raise ValueError("META_APP_ID must be set")
        if not settings.META_APP_SECRET:
            raise ValueError("META_APP_SECRET must be set")
        if not settings.META_OAUTH_REDIRECT_URI:
            raise ValueError("META_OAUTH_REDIRECT_URI must be set")

        self.app_id = settings.META_APP_ID
        self.app_secret = settings.META_APP_SECRET
        self.redirect_uri = settings.META_OAUTH_REDIRECT_URI
        self.api_version = settings.META_GRAPH_API_VERSION
        self.base_url = f"https://graph.facebook.com/{self.api_version}"
        self.timeout = 30.0  # seconds

    def _handle_error(self, response: httpx.Response) -> None:
        """Parse Meta Graph API error response and raise MetaAPIError.

        Meta error format (per docs/04-meta-api-contracts.md section 6):
        {
          "error": {
            "message": "...",
            "type": "OAuthException",
            "code": 190,
            "error_subcode": ...
          }
        }
        """
        try:
            error_body = response.json()
            if "error" in error_body:
                error = error_body["error"]
                code = error.get("code", 0)
                message = error.get("message", "Unknown error")
                error_type = error.get("type", "unknown")

                # Map common error codes
                if code == 190:
                    # Invalid or expired access token
                    raise MetaAPIError(code, message, "invalid_token")
                elif code == 100:
                    # Invalid parameter
                    raise MetaAPIError(code, message, "invalid_parameter")
                else:
                    raise MetaAPIError(code, message, error_type)
        except (ValueError, KeyError):
            # Response is not valid JSON or doesn't have expected structure
            pass

        # Fallback if we couldn't parse the error
        raise MetaAPIError(
            response.status_code,
            f"HTTP {response.status_code}: {response.text[:200]}",
            "http_error",
        )

    async def exchange_code_for_token(self, code: str) -> Dict[str, Any]:
        """Exchange authorization code for short-lived user access token.

        Per docs/04-meta-api-contracts.md section 2.3:
        GET /oauth/access_token?client_id=...&client_secret=...&redirect_uri=...&code=...

        Args:
            code: The authorization code from Meta OAuth callback

        Returns:
            Dict with keys: access_token, token_type, expires_in

        Raises:
            MetaAPIError: If the API call fails
        """
        url = f"{self.base_url}/oauth/access_token"
        params = {
            "client_id": self.app_id,
            "client_secret": self.app_secret,
            "redirect_uri": self.redirect_uri,
            "code": code,
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(url, params=params)

            if response.status_code != 200:
                self._handle_error(response)

            return response.json()

    async def exchange_for_long_lived(self, short_lived_token: str) -> Dict[str, Any]:
        """Exchange short-lived token for long-lived user token.

        Per docs/04-meta-api-contracts.md section 2.4:
        GET /oauth/access_token?grant_type=fb_exchange_token&client_id=...
        &client_secret=...&fb_exchange_token=...

        Returns a long-lived user token (~60 days). Page tokens derived from this
        are effectively non-expiring.

        Args:
            short_lived_token: The short-lived access token

        Returns:
            Dict with keys: access_token, token_type, expires_in

        Raises:
            MetaAPIError: If the API call fails
        """
        url = f"{self.base_url}/oauth/access_token"
        params = {
            "grant_type": "fb_exchange_token",
            "client_id": self.app_id,
            "client_secret": self.app_secret,
            "fb_exchange_token": short_lived_token,
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(url, params=params)

            if response.status_code != 200:
                self._handle_error(response)

            return response.json()

    async def list_accounts(self, long_lived_token: str) -> List[Dict[str, Any]]:
        """List user's Pages and linked Instagram Business accounts.

        Per docs/04-meta-api-contracts.md section 2.5:
        GET /me/accounts?access_token=...&fields=id,name,access_token,
        instagram_business_account{id,username}

        Args:
            long_lived_token: The long-lived user access token

        Returns:
            List of Page dicts, each with:
            - id: Page ID
            - name: Page name
            - access_token: Page access token
            - instagram_business_account (optional): {id, username}

        Raises:
            MetaAPIError: If the API call fails
        """
        url = f"{self.base_url}/me/accounts"
        params = {
            "access_token": long_lived_token,
            "fields": "id,name,access_token,instagram_business_account{id,username}",
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(url, params=params)

            if response.status_code != 200:
                self._handle_error(response)

            data = response.json()
            return data.get("data", [])

    async def fetch_page_feed(
        self, page_token: str, page_id: str
    ) -> List[Dict[str, Any]]:
        """Fetch recent posts with ALL their comments from a Page's feed.

        Per Decision #032: fetch by pagination (bounded by POSTS_PER_POLL),
        NOT by a `since` time window — dedup happens downstream on upsert.

        GET /{page_id}/feed?fields=id,message,created_time,
        comments{id,from{id,name},message,created_time}&limit=...

        Follows paging.next for posts up to the POSTS_PER_POLL cap, and for
        each post follows the nested comments.paging.next to collect every
        comment (comments paginate independently per post — confirmed live).

        Args:
            page_token: The Page access token
            page_id: The Page's external account id

        Returns:
            Flat list of post dicts (id, message, created_time), each with a
            "comments" key holding a plain list of comment dicts. Comments may
            lack a "from" key entirely (Decision #023 / handoff §5.6).

        Raises:
            MetaAPIError: If the API call fails. Code 190 (invalid/expired
                token) propagates so the caller can mark the account.
        """
        url = f"{self.base_url}/{page_id}/feed"
        params = {
            "access_token": page_token,
            "fields": "id,message,created_time,"
            "comments{id,from{id,name},message,created_time}",
            "limit": settings.POSTS_PER_POLL,
        }

        posts: List[Dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            next_url: str | None = None
            while len(posts) < settings.POSTS_PER_POLL:
                if next_url is None:
                    response = await client.get(url, params=params)
                else:
                    # paging.next is a full URL (token + cursor included)
                    response = await client.get(next_url)

                if response.status_code != 200:
                    self._handle_error(response)

                data = response.json()
                for post in data.get("data", []):
                    if len(posts) >= settings.POSTS_PER_POLL:
                        break
                    flat_post = dict(post)
                    flat_post["comments"] = await self._collect_all_comments(
                        client, post
                    )
                    posts.append(flat_post)

                next_url = data.get("paging", {}).get("next")
                if not next_url:
                    break

        return posts

    async def _collect_all_comments(
        self, client: httpx.AsyncClient, post: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """Collect all comments of one post, following comments.paging.next.

        Args:
            client: The AsyncClient shared across this feed fetch
            post: A post dict as returned by /feed (nested comments object)

        Returns:
            Plain list of comment dicts (empty if the post has no comments)

        Raises:
            MetaAPIError: If a comments-page fetch fails
        """
        comments_obj = post.get("comments")
        if not comments_obj:
            return []

        comments: List[Dict[str, Any]] = list(comments_obj.get("data", []))
        next_url = comments_obj.get("paging", {}).get("next")
        while next_url:
            response = await client.get(next_url)
            if response.status_code != 200:
                self._handle_error(response)
            page = response.json()
            comments.extend(page.get("data", []))
            next_url = page.get("paging", {}).get("next")

        return comments


# Singleton instance
meta_client = MetaClient()
