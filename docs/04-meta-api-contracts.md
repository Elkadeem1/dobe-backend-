# dobe-MVP — Meta API Contracts

Everything we need from Meta: OAuth 2.0 flow, webhook subscription, webhook payloads, and Graph API endpoints. Endpoint paths use the latest stable Graph API version available at build time — current target is `v23.0` but verify in `06-decisions-log.md` before locking.

**Architecture note:** Per Decision #016, all OAuth and webhook endpoints are owned by the **FastAPI backend on Railway**. n8n is not on the synchronous request path for any Meta-facing traffic. n8n only consumes data after FastAPI has staged it in Supabase.

---

## 0. Base URLs

| Layer | Base URL |
|---|---|
| FastAPI (Railway, production) | `https://<railway-app-domain>` (TBD at deploy) |
| FastAPI (local dev) | `http://localhost:8000`, exposed via `ngrok` for Meta callback testing |
| n8n (Easypanel) | `https://dobe.n8n.muslim-host.com` (internal only — never called by Meta or by the frontend) |

The Meta App Dashboard is configured with the Railway production URL for both OAuth redirect and webhook callback. During local development, use the ngrok URL temporarily and revert to production after testing.

---

## 1. Meta App Configuration (one-time, in App Dashboard)

Required setup before any code runs:

- **App type:** Business.
- **Products added:** Facebook Login for Business, Instagram Graph API, Webhooks.
- **Permissions requested:** `pages_show_list`, `pages_read_engagement`, `pages_manage_metadata`, `pages_read_user_content`, `pages_messaging`, `instagram_basic`, `instagram_manage_comments`, `instagram_manage_messages`, `business_management`.
- **OAuth redirect URI:** `https://<railway-app-domain>/auth/meta/callback` — must match exactly what FastAPI sends in section 2.
- **Webhook callback URL:** `https://<railway-app-domain>/webhooks/meta` — must be HTTPS.
- **Webhook verify token:** a random string stored in `META_WEBHOOK_VERIFY_TOKEN` env var on FastAPI, and in `webhook_subscriptions.verify_token` for each subscription record.
- **App secret:** stored in `META_APP_SECRET` env var on FastAPI, used to verify webhook signatures.

All five secrets above live in **FastAPI env vars on Railway**, never in n8n.

---

## 2. OAuth 2.0 Flow (owned by FastAPI)

### 2.1 Initiate

**Endpoint:** `GET https://<railway-app-domain>/auth/meta/initiate`

The frontend redirects the manager to this endpoint with the client's session JWT in the `Authorization` header. FastAPI:

1. Verifies the JWT and resolves `client_id`.
2. Generates a CSRF nonce, stores it in `oauth_state_nonces` with `client_id`, `created_at`, and `expires_at` (10 minutes).
3. Builds a signed `state` parameter — an HMAC-SHA256 of `{client_id, nonce, exp}` using `OAUTH_STATE_SIGNING_SECRET` from FastAPI env.
4. Redirects (302) to:
https://www.facebook.com/v23.0/dialog/oauth
?client_id=<META_APP_ID>
&redirect_uri=<URL-encoded: https://<railway-app-domain>/auth/meta/callback>
&state=<signed state>
&scope=pages_show_list,pages_read_engagement,pages_manage_metadata,pages_read_user_content,pages_messaging,instagram_basic,instagram_manage_comments,instagram_manage_messages,business_management
&response_type=code

### 2.2 Callback

**Endpoint:** `GET https://<railway-app-domain>/auth/meta/callback?code=<code>&state=<state>`

Meta redirects back to this FastAPI endpoint. FastAPI:

1. Parses `state`, verifies its HMAC signature using `OAUTH_STATE_SIGNING_SECRET`. Reject if invalid.
2. Looks up the nonce in `oauth_state_nonces`. Reject if not found, expired, or already consumed.
3. Marks the nonce as consumed (`consumed_at = now()`).
4. Resolves `client_id` from the state payload.
5. Exchanges the code for a short-lived user access token (see 2.3).
6. Exchanges the short-lived token for a long-lived one (see 2.4).
7. Lists the user's Pages and IG Business accounts (see 2.5).
8. For each Page / IG account the user grants, stores it in `platform_accounts` and writes the token to Supabase Vault.
9. If both an FB Page and a linked IG account are granted, creates a `linked_accounts` row.
10. Returns 302 redirect to the frontend success URL (or failure URL on error).

### 2.3 Code → Short-Lived Token

FastAPI calls (via `httpx`):
GET https://graph.facebook.com/v23.0/oauth/access_token
?client_id=<META_APP_ID>
&client_secret=<META_APP_SECRET>
&redirect_uri=<same redirect as initiate>
&code=<code from callback>

Returns:
```json
{
  "access_token": "EAAG...",
  "token_type": "bearer",
  "expires_in": 5183944
}
```

### 2.4 Short-Lived → Long-Lived Token
GET https://graph.facebook.com/v23.0/oauth/access_token
?grant_type=fb_exchange_token
&client_id=<META_APP_ID>
&client_secret=<META_APP_SECRET>
&fb_exchange_token=<short-lived token>

Returns a long-lived user token (~60 days). Use this only to obtain Page access tokens — Page tokens derived from a long-lived user token are themselves long-lived (effectively non-expiring as long as the user doesn't change their password or revoke the app).

### 2.5 List Pages and IG Accounts
GET https://graph.facebook.com/v23.0/me/accounts
?access_token=<long-lived user token>
&fields=id,name,access_token,instagram_business_account{id,username}

Returns:
```json
{
  "data": [
    {
      "id": "<page_id>",
      "name": "Brand Page",
      "access_token": "EAAG...<page-specific token>",
      "instagram_business_account": {
        "id": "<ig_business_id>",
        "username": "brandhandle"
      }
    }
  ]
}
```

For each Page (FastAPI logic):
- Insert a `platform_accounts` row with `platform = 'facebook'`, `external_account_id = page.id`, and the Page access token stored via Vault.
- If `instagram_business_account` exists, insert a second row with `platform = 'instagram'` and the same Page token (IG Graph API uses the linked Page token). Then create a `linked_accounts` row.

---

## 3. Webhook Subscription (owned by FastAPI)

After saving each platform account, FastAPI subscribes its webhook fields.

### 3.1 Subscribe a Page to Webhooks
POST https://graph.facebook.com/v23.0/<page_id>/subscribed_apps
?subscribed_fields=feed,messages,messaging_postbacks
&access_token=<page access token>

Subscribed fields:
- `feed` — covers comments on Page posts.
- `messages` — covers DMs to the Page.

For IG comments and DMs:
POST https://graph.facebook.com/v23.0/<ig_business_id>/subscribed_apps
?subscribed_fields=comments,messages
&access_token=<page access token>

After a successful subscription, FastAPI writes a row to `webhook_subscriptions`.

### 3.2 Webhook Verification (one-time per Meta callback URL)

**Endpoint:** `GET https://<railway-app-domain>/webhooks/meta`

Meta sends:
?hub.mode=subscribe
&hub.challenge=<random-string>
&hub.verify_token=<our verify token>

FastAPI:
1. Checks `hub.mode == 'subscribe'`.
2. Checks `hub.verify_token == META_WEBHOOK_VERIFY_TOKEN` (using `hmac.compare_digest`).
3. If both match, responds with `200 OK` and the `hub.challenge` value as plain text.
4. Otherwise responds with `403`.

---

## 4. Webhook Payload Reception (owned by FastAPI)

**Endpoint:** `POST https://<railway-app-domain>/webhooks/meta`

### 4.1 Headers

Every incoming POST includes:
- `Content-Type: application/json`
- `X-Hub-Signature-256: sha256=<hmac>` — verify against `META_APP_SECRET` using the raw request body.

### 4.2 Signature Validation

FastAPI must read the raw request body **before** any JSON parsing, because signature is computed over raw bytes.

```python
expected = "sha256=" + hmac.new(
    META_APP_SECRET.encode(),
    raw_body,
    hashlib.sha256
).hexdigest()
if not hmac.compare_digest(header_value, expected):
    return Response(status_code=403)
```

`hmac.compare_digest` is required (constant-time comparison — see Coding Rule #20).

### 4.3 Sample Payload — FB Page Comment

```json
{
  "object": "page",
  "entry": [
    {
      "id": "<page_id>",
      "time": 1736953200,
      "changes": [
        {
          "field": "feed",
          "value": {
            "from": { "id": "<commenter_user_id>", "name": "Commenter Name" },
            "post_id": "<page_id>_<post_id>",
            "comment_id": "<comment_id>",
            "created_time": 1736953190,
            "item": "comment",
            "verb": "add",
            "message": "Comment text here"
          }
        }
      ]
    }
  ]
}
```

### 4.4 Sample Payload — IG Comment

```json
{
  "object": "instagram",
  "entry": [
    {
      "id": "<ig_business_id>",
      "time": 1736953200,
      "changes": [
        {
          "field": "comments",
          "value": {
            "from": { "id": "<commenter_id>", "username": "commenter_handle" },
            "media": { "id": "<media_id>" },
            "id": "<comment_id>",
            "text": "Comment text here"
          }
        }
      ]
    }
  ]
}
```

### 4.5 Sample Payload — DM (FB Messenger)

```json
{
  "object": "page",
  "entry": [
    {
      "id": "<page_id>",
      "time": 1736953200,
      "messaging": [
        {
          "sender": { "id": "<sender_id>" },
          "recipient": { "id": "<page_id>" },
          "timestamp": 1736953190,
          "message": { "mid": "<message_id>", "text": "DM text" }
        }
      ]
    }
  ]
}
```

### 4.6 Receiver Behavior (FastAPI)

The FastAPI receiver does exactly three things and nothing else (per Coding Rule #5):

1. Verify signature.
2. Insert raw payload into `webhook_events` (one row per top-level entry, or one row per request — see contract below).
3. Return `200 OK`.

No Graph API calls. No LLM calls. No enrichment. All processing happens downstream in n8n.

---

## 5. FastAPI → n8n Handoff (Collection Trigger)

After FastAPI stages a webhook payload in `webhook_events`, n8n picks it up via one of two mechanisms (final choice deferred to Phase D per Decision #016):

**Option 1 — Polling:** n8n's collection workflow runs every 30 seconds, selects rows from `webhook_events` where `processed_at is null`, processes them, marks `processed_at = now()` on success.

**Option 2 — Push trigger:** FastAPI calls an n8n webhook with the `webhook_events.id` after staging, authenticated with the shared secret in `X-Internal-Auth` header.

Either way:
- The contract is the `webhook_events` row schema (defined in `02-database-schema.md`).
- n8n never reads back into FastAPI for additional context.
- All Graph API enrichment calls (section 6 below) are made from **n8n**, using Page tokens decrypted via Supabase Vault.

---

## 6. Graph API — Enrichment Calls (made from n8n)

After parsing a webhook event in the n8n collection workflow, additional context is fetched as needed.

### 6.1 Fetch Comment Details (FB)
GET https://graph.facebook.com/v23.0/<comment_id>
?fields=id,from{id,name,picture},message,created_time,permalink_url,parent
&access_token=<page token>

### 6.2 Fetch Comment Details (IG)
GET https://graph.facebook.com/v23.0/<comment_id>
?fields=id,from{id,username},text,timestamp,parent_id,media{id,permalink}
&access_token=<page token>

### 6.3 Fetch Post Details (when first encountering a post)
GET https://graph.facebook.com/v23.0/<post_id>
?fields=id,message,created_time,permalink_url,attachments
&access_token=<page token>

### 6.4 Fetch Conversation History (for DMs)
GET https://graph.facebook.com/v23.0/<page_id>/conversations
?user_id=<user_id>
&fields=messages{id,from,to,message,created_time}
&access_token=<page token>

---

## 7. Error Handling

Common error codes and the right response. Applies wherever the Graph API is called — FastAPI for token operations, n8n for enrichment.

| Code | Meaning | Action |
|---|---|---|
| 190 | Token expired/invalid | Mark `platform_accounts.status = 'expired'`, alert |
| 100 | Invalid parameter | Log payload, do not retry |
| 4 / 17 / 32 | Rate limit | Back off exponentially, retry after `X-Business-Use-Case-Usage` header indicates |
| 200 | Permission denied | Re-prompt user for OAuth, mark account as needing reconnection |
| 803 | Object does not exist | Comment likely deleted — mark interaction as `deleted` (future enhancement) |

---

## 8. Token Refresh Cron

A daily scheduled job (FastAPI cron task OR n8n scheduled workflow — final placement TBD):

```sql
select id, client_id, external_account_id
from platform_accounts
where status = 'active'
  and token_expires_at is not null
  and token_expires_at < now() + interval '7 days';
```

For each row, call the long-lived token refresh endpoint (same as 2.4 using the existing token as `fb_exchange_token`) and update the Vault secret and `token_expires_at`.

Page tokens derived from a long-lived user token typically do not expire, so this primarily matters if we ever store user tokens directly.

**Where this lives:** Probably FastAPI (since it owns token operations), but it has no security-critical request/response, so n8n is acceptable too. Decide during implementation based on which is simpler.

---

## 9. FastAPI Env Vars — Required for Meta Integration

These all live in Railway env, never in n8n, never in code, never in `dobe_config`.

| Variable | Purpose |
|---|---|
| `META_APP_ID` | Meta app identifier (not strictly secret, but kept with the others) |
| `META_APP_SECRET` | Used for webhook HMAC verification + token exchange |
| `META_GRAPH_API_VERSION` | `v23.0` — single source of truth for the version |
| `META_OAUTH_REDIRECT_URI` | Full callback URL, matches Meta App Dashboard |
| `META_OAUTH_SCOPES` | Comma-separated list, matches section 1 |
| `META_WEBHOOK_VERIFY_TOKEN` | Random string for webhook verification challenge |
| `OAUTH_STATE_SIGNING_SECRET` | HMAC key for the OAuth `state` parameter |
| `OAUTH_SUCCESS_REDIRECT_URL` | Frontend URL after successful OAuth |
| `OAUTH_FAILURE_REDIRECT_URL` | Frontend URL after failed OAuth |
| `SUPABASE_URL` | For FastAPI's Supabase client |
| `SUPABASE_SERVICE_ROLE_KEY` | For FastAPI's privileged DB operations |
| `SUPABASE_JWT_SECRET` | For verifying frontend JWTs |
| `N8N_INTERNAL_TRIGGER_URL` | Where FastAPI POSTs to trigger collection (if Option 2 from §5) |
| `N8N_INTERNAL_AUTH_SECRET` | Shared secret in `X-Internal-Auth` header for FastAPI → n8n |

Document all of these in `.env.example` per Coding Rule #13.
