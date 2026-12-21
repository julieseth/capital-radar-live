"""Settings read from the environment (and a local .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

# 13F filings for periods before Q4 2022 report values in thousands of dollars.
# The pipeline never ingests them.
EARLIEST_PERIOD = date(2022, 12, 31)


class ConfigError(RuntimeError):
    """A required setting is missing or invalid."""


@dataclass(frozen=True)
class Settings:
    sec_user_agent: str
    openfigi_api_key: str | None
    quarters: int
    data_dir: Path
    # Where `cloud-run` keeps its state and publishes: gs://bucket or a local folder.
    data_bucket: str | None = None

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "capital_radar.sqlite"

    @property
    def export_dir(self) -> Path:
        return self.data_dir / "exports"


def _optional(value: str) -> str | None:
    """An optional secret: empty or "none" (a placeholder in Secret Manager) means unset."""
    value = value.strip()
    return None if value.lower() in ("", "none") else value


def load_settings(env_file: Path | None = None) -> Settings:
    load_dotenv(env_file)
    user_agent = os.environ.get("SEC_USER_AGENT", "").strip()
    if not user_agent or "@" not in user_agent:
        raise ConfigError(
            "SEC_USER_AGENT must be set to '<app name> <contact email>' (see .env.example)"
        )
    try:
        quarters = int(os.environ.get("QUARTERS", "5"))
    except ValueError as exc:
        raise ConfigError("QUARTERS must be an integer") from exc
    if quarters < 1:
        raise ConfigError("QUARTERS must be at least 1")
    return Settings(
        sec_user_agent=user_agent,
        openfigi_api_key=_optional(os.environ.get("OPENFIGI_API_KEY", "")),
        quarters=quarters,
        data_dir=Path(os.environ.get("DATA_DIR", "./data")).expanduser().resolve(),
        data_bucket=os.environ.get("DATA_BUCKET", "").strip() or None,
    )
