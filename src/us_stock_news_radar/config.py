"""Configuration and environment settings loader."""

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from us_stock_news_radar.models import RadarError


@dataclass
class AppSettings:
    """Runtime settings sourced from environment variables."""

    feishu_webhook_url: Optional[str]
    feishu_secret: Optional[str]
    dingtalk_webhook_url: Optional[str]
    dingtalk_secret: Optional[str]
    wecom_webhook_url: Optional[str]
    sec_user_agent: str
    llm_api_key: Optional[str]
    llm_base_url: str
    llm_model: str

    @classmethod
    def from_env(cls) -> "AppSettings":
        """Create settings from process environment variables.

        Returns:
            Populated AppSettings instance.
        """
        return cls(
            feishu_webhook_url=_clean_env("FEISHU_WEBHOOK_URL"),
            feishu_secret=_clean_env("FEISHU_SECRET"),
            dingtalk_webhook_url=_clean_env("DINGTALK_WEBHOOK_URL"),
            dingtalk_secret=_clean_env("DINGTALK_SECRET"),
            wecom_webhook_url=_clean_env("WECOM_WEBHOOK_URL"),
            sec_user_agent=(
                _clean_env("SEC_USER_AGENT")
                or "USStockNewsRadar/1.0 (contact@example.com)"
            ),
            llm_api_key=_clean_env("LLM_API_KEY"),
            llm_base_url=(
                _clean_env("LLM_BASE_URL") or "https://api.openai.com/v1"
            ).rstrip("/"),
            llm_model=_clean_env("LLM_MODEL") or "gpt-4o-mini",
        )


def _clean_env(name: str) -> Optional[str]:
    """Return stripped env var value or None if unset/blank."""
    value = os.environ.get(name, "").strip()
    return value if value else None


def load_config(path: Path) -> Dict[str, Any]:
    """Load watchlist and source configuration from a YAML file.

    Args:
        path: Path to the YAML configuration file.

    Returns:
        Parsed configuration dictionary.

    Raises:
        RadarError: If the file cannot be read or parsed as a mapping.
    """
    if not path.exists():
        raise RadarError(f"Configuration file not found: {path}")

    try:
        with path.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError) as exc:
        raise RadarError(f"Failed to load config {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise RadarError(f"Configuration must be a YAML mapping: {path}")

    return data
