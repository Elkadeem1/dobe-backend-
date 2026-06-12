"""Meta webhook signature verification (X-Hub-Signature-256).

See docs/04-meta-api-contracts.md §4.2 and docs/03-coding-rules.md Rule #20.
The signature is an HMAC-SHA256 of the raw request body, keyed with the Meta
app secret, sent as "sha256=<hexdigest>".
"""

import hashlib
import hmac

_SIGNATURE_PREFIX = "sha256="


def verify_webhook_signature(
    raw_body: bytes,
    signature_header: str | None,
    app_secret: str,
) -> bool:
    """Verify a Meta X-Hub-Signature-256 header against the raw request body.

    Args:
        raw_body: The raw, unparsed request body bytes (signature is computed
            over raw bytes, before any JSON parsing).
        signature_header: Value of the X-Hub-Signature-256 header, expected
            format "sha256=<hexdigest>". May be None if the header is absent.
        app_secret: The Meta app secret used as the HMAC key (UTF-8 encoded).

    Returns:
        True only if the header is well-formed and its digest matches the
        HMAC-SHA256 of raw_body. All failure paths return False; no exceptions
        are raised and nothing is logged here (the router logs failures).
    """
    if not signature_header or not signature_header.startswith(_SIGNATURE_PREFIX):
        return False

    received_digest = signature_header[len(_SIGNATURE_PREFIX):]
    expected_digest = hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(received_digest, expected_digest)
