"""Webhook notifiers for Feishu (Lark), DingTalk, and WeCom."""

import base64
import hashlib
import hmac
import logging
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

import requests

from us_stock_news_radar.config import AppSettings
from us_stock_news_radar.models import NotifierError

logger = logging.getLogger(__name__)

WEBHOOK_TIMEOUT_SEC = 10
WECOM_MAX_BYTES = 3800
FONT_TAG_RE = re.compile(r"</?font[^>]*>")


def strip_font_tags(markdown_body: str) -> str:
    """Remove Feishu-only <font> color tags for other channels."""
    return FONT_TAG_RE.sub("", markdown_body)


def sign_feishu(timestamp: str, secret: str) -> str:
    """Compute Feishu custom bot HMAC-SHA256 signature."""
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def sign_dingtalk(timestamp: str, secret: str) -> str:
    """Compute DingTalk custom bot URL-encoded HMAC-SHA256 signature."""
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(
        secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return quote_plus(base64.b64encode(hmac_code).decode("utf-8"))


def truncate_utf8_bytes(text: str, max_bytes: int) -> str:
    """Safely truncate a UTF-8 string to fit within a byte limit."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    suffix = "\n\n...(内容过长已截断)"
    budget = max(0, max_bytes - len(suffix.encode("utf-8")))
    clipped = encoded[:budget].decode("utf-8", errors="ignore")
    return clipped + suffix


def send_feishu(
    webhook_url: str,
    title: str,
    markdown_body: str,
    secret: Optional[str] = None,
) -> None:
    """Send an interactive Markdown card to a Feishu group webhook."""
    payload: Dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": title},
                "template": "blue",
            },
            "elements": [
                {"tag": "markdown", "content": markdown_body},
            ],
        },
    }
    if secret:
        ts = str(int(time.time()))
        payload["timestamp"] = ts
        payload["sign"] = sign_feishu(ts, secret)

    resp = requests.post(webhook_url, json=payload, timeout=WEBHOOK_TIMEOUT_SEC)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code", 0) != 0 and data.get("StatusCode", 0) != 0:
        raise NotifierError(f"Feishu webhook error: {data}")


def send_dingtalk(
    webhook_url: str,
    title: str,
    markdown_body: str,
    secret: Optional[str] = None,
) -> None:
    """Send a Markdown message to a DingTalk group webhook."""
    target_url = webhook_url
    if secret:
        ts = str(int(time.time() * 1000))
        sig = sign_dingtalk(ts, secret)
        sep = "&" if "?" in target_url else "?"
        target_url = f"{target_url}{sep}timestamp={ts}&sign={sig}"

    payload = {
        "msgtype": "markdown",
        "markdown": {
            "title": title,
            "text": markdown_body,
        },
    }
    resp = requests.post(target_url, json=payload, timeout=WEBHOOK_TIMEOUT_SEC)
    resp.raise_for_status()
    data = resp.json()
    if data.get("errcode", 0) != 0:
        raise NotifierError(f"DingTalk webhook error: {data}")


def send_wecom(
    webhook_url: str,
    markdown_body: str,
) -> None:
    """Send a Markdown message to a WeCom (企业微信) group webhook."""
    safe_body = truncate_utf8_bytes(markdown_body, WECOM_MAX_BYTES)
    payload = {
        "msgtype": "markdown",
        "markdown": {
            "content": safe_body,
        },
    }
    resp = requests.post(webhook_url, json=payload, timeout=WEBHOOK_TIMEOUT_SEC)
    resp.raise_for_status()
    data = resp.json()
    if data.get("errcode", 0) != 0:
        raise NotifierError(f"WeCom webhook error: {data}")


def dispatch_notifications(
    title: str,
    markdown_body: str,
    settings: AppSettings,
) -> List[str]:
    """Send notifications to all configured webhook channels.

    Args:
        title: Notification title.
        markdown_body: Formatted Markdown body.
        settings: Runtime settings containing webhook URLs/secrets.

    Returns:
        List of channel names that succeeded.

    Raises:
        NotifierError: If channels were configured but all failed.
    """
    sent_channels: List[str] = []
    errors: List[str] = []

    if settings.feishu_webhook_url:
        try:
            send_feishu(
                settings.feishu_webhook_url,
                title,
                markdown_body,
                secret=settings.feishu_secret,
            )
            sent_channels.append("feishu")
        except Exception as exc:
            errors.append(f"feishu: {exc}")

    if settings.dingtalk_webhook_url:
        try:
            send_dingtalk(
                settings.dingtalk_webhook_url,
                title,
                strip_font_tags(markdown_body),
                secret=settings.dingtalk_secret,
            )
            sent_channels.append("dingtalk")
        except Exception as exc:
            errors.append(f"dingtalk: {exc}")

    if settings.wecom_webhook_url:
        try:
            send_wecom(settings.wecom_webhook_url, strip_font_tags(markdown_body))
            sent_channels.append("wecom")
        except Exception as exc:
            errors.append(f"wecom: {exc}")

    if not any(
        [
            settings.feishu_webhook_url,
            settings.dingtalk_webhook_url,
            settings.wecom_webhook_url,
        ]
    ):
        logger.warning("No webhook URLs configured; skipping notification dispatch.")
        return []

    if errors and not sent_channels:
        raise NotifierError("All configured webhooks failed: " + "; ".join(errors))
    if errors:
        logger.warning("Partial webhook failure: %s", "; ".join(errors))

    return sent_channels
