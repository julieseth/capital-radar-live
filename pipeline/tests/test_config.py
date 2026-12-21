"""Settings from the environment."""

from __future__ import annotations

from pathlib import Path

import pytest

from capital_radar.config import ConfigError, load_settings

EMPTY_ENV_FILE = Path("/nonexistent/.env")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SEC_USER_AGENT", "OPENFIGI_API_KEY", "QUARTERS", "DATA_DIR", "DATA_BUCKET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SEC_USER_AGENT", "Test test@example.com")


@pytest.mark.parametrize(("value", "expected"), [("", None), ("none", None), ("NONE ", None)])
def test_openfigi_placeholder_means_no_key(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: str | None
) -> None:
    monkeypatch.setenv("OPENFIGI_API_KEY", value)
    assert load_settings(EMPTY_ENV_FILE).openfigi_api_key is expected


def test_openfigi_key_and_bucket_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENFIGI_API_KEY", " abc ")
    monkeypatch.setenv("DATA_BUCKET", "gs://example-data")
    settings = load_settings(EMPTY_ENV_FILE)
    assert settings.openfigi_api_key == "abc"
    assert settings.data_bucket == "gs://example-data"


def test_user_agent_must_carry_a_contact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEC_USER_AGENT", "no contact")
    with pytest.raises(ConfigError):
        load_settings(EMPTY_ENV_FILE)
