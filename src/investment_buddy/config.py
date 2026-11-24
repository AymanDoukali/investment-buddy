"""config.yaml (non-secret settings), validated."""

import yaml
from pydantic import BaseModel, field_validator

from investment_buddy.captures import ROOT

CONFIG_PATH = ROOT / "config.yaml"
ENV_PATH = ROOT / ".env"  # secrets only (IG_EMAIL, IG_PASSWORD); git-ignored


class IgConfig(BaseModel):
    login_url: str
    portfolio_url: str
    activity_url: str
    instrument_url: str

    @field_validator("instrument_url")
    @classmethod
    def has_placeholder(cls, v: str) -> str:
        if "{instrument_id}" not in v:
            raise ValueError("instrument_url must contain {instrument_id}")
        return v


class CollectorConfig(BaseModel):
    wait_timeout_seconds: int
    manual_login_timeout_seconds: int
    login_timeout_seconds: int
    max_new_instruments_per_run: int
    pause_between_instruments_seconds: int


class Config(BaseModel):
    ig: IgConfig
    collector: CollectorConfig


def load(path=CONFIG_PATH) -> Config:
    return Config.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def load_env(path=ENV_PATH) -> dict[str, str]:
    """KEY=VALUE lines of .env; empty if the file does not exist. Values are never printed or logged."""
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                values[key.strip()] = value
    return values
