import pytest
from cryptography.fernet import Fernet

from app.errors import ConfigurationError
from app.security import SecretBox, redact, redact_data, safe_url


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("Authorization: Bearer abcdef1234567890", "abcdef1234567890"),
        ("password=hunter2 next", "hunter2"),
        ('{"api_key": "abc123"}', "abc123"),
        ("postgres://user:s3cret@db:5432/app", "s3cret"),
        ("key sk-ant-REDACTED used", "sk-ant-REDACTED"),
        ("aws AKIAABCDEFGHIJKLMNOP", "AKIAABCDEFGHIJKLMNOP"),
        ("jwt eyJhbGciOiJI.eyJzdWIiOiIx.c2lnbmF0dXJl", "eyJzdWIiOiIx"),
        ("mail ops@example.com", "ops@example.com"),
        ("card 4111 1111 1111 1111", "4111 1111 1111 1111"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----", "MIIabc"),
    ],
)
def test_redact_removes_secrets(text: str, secret: str) -> None:
    result = redact(text)
    assert secret not in result
    assert "[REDACTED" in result


def test_redact_keeps_operational_text() -> None:
    text = "Upstream inference-engine timed out after 5003 ms (attempt 2 of 3)"
    assert redact(text) == text


def test_redact_data_walks_nested_values() -> None:
    assert redact_data({"a": ["password=x1", 5]}) == {"a": ["password=[REDACTED]", 5]}


def test_secret_box_round_trip_and_wrong_key() -> None:
    box = SecretBox(Fernet.generate_key().decode())
    token = box.encrypt({"token": "abc"})
    assert token and "abc" not in token
    assert box.decrypt(token) == {"token": "abc"}
    with pytest.raises(ConfigurationError, match="cannot be decrypted"):
        SecretBox(Fernet.generate_key().decode()).decrypt(token)


def test_secret_box_without_key_refuses_to_store() -> None:
    assert SecretBox(None).encrypt({}) is None
    with pytest.raises(ConfigurationError, match="APP_SECRET_KEY"):
        SecretBox(None).encrypt({"token": "abc"})


def test_safe_url_drops_credentials() -> None:
    assert safe_url("https://u:p@host:9200/x?token=1#f") == "https://host:9200/x"
