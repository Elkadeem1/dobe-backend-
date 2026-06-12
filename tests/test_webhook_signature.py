"""Tests for Meta webhook signature verification (Rule #20: hand-verified
reference values — expected hexdigests below were computed in a separate
Python REPL and hardcoded, not derived by calling the code under test).
"""

from app.services.webhook_signature import verify_webhook_signature

APP_SECRET = "test_secret_123"

RAW_BODY = b'{"object":"page","entry":[]}'
# Reference value computed in a separate REPL:
# python3 -c "import hmac,hashlib;print(hmac.new(b'test_secret_123', b'{\"object\":\"page\",\"entry\":[]}', hashlib.sha256).hexdigest())"
RAW_BODY_HEX = "c3e45feea39bca9b7ada0a4edc6a5c74039f5b6f16818c6630af092015949689"

ARABIC_BODY = '{"message":"المنتج ممتاز"}'.encode("utf-8")
# Reference value computed in a separate REPL:
# python3 -c "import hmac,hashlib;print(hmac.new(b'test_secret_123', '{\"message\":\"المنتج ممتاز\"}'.encode('utf-8'), hashlib.sha256).hexdigest())"
ARABIC_BODY_HEX = "f2d9db5a14931dcd337d4092b4cdfd276b48526b21d2b312e76f70863dbef49b"


def test_known_good_signature():
    assert verify_webhook_signature(
        RAW_BODY, f"sha256={RAW_BODY_HEX}", APP_SECRET
    ) is True


def test_tampered_body_rejected():
    tampered_body = RAW_BODY.replace(b"page", b"pago")
    assert tampered_body != RAW_BODY
    assert verify_webhook_signature(
        tampered_body, f"sha256={RAW_BODY_HEX}", APP_SECRET
    ) is False


def test_tampered_signature_rejected():
    # Flip the last hex char (9 -> a).
    tampered_hex = RAW_BODY_HEX[:-1] + "a"
    assert tampered_hex != RAW_BODY_HEX
    assert verify_webhook_signature(
        RAW_BODY, f"sha256={tampered_hex}", APP_SECRET
    ) is False


def test_missing_header_rejected():
    assert verify_webhook_signature(RAW_BODY, None, APP_SECRET) is False


def test_empty_header_rejected():
    assert verify_webhook_signature(RAW_BODY, "", APP_SECRET) is False


def test_wrong_prefix_rejected():
    assert verify_webhook_signature(
        RAW_BODY, f"sha1={RAW_BODY_HEX}", APP_SECRET
    ) is False


def test_unicode_body():
    assert verify_webhook_signature(
        ARABIC_BODY, f"sha256={ARABIC_BODY_HEX}", APP_SECRET
    ) is True
    # Flip one byte of the UTF-8 encoded Arabic body.
    flipped = bytes([ARABIC_BODY[0] ^ 0x01]) + ARABIC_BODY[1:]
    assert flipped != ARABIC_BODY
    assert verify_webhook_signature(
        flipped, f"sha256={ARABIC_BODY_HEX}", APP_SECRET
    ) is False
