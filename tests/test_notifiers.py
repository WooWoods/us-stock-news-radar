"""Unit tests for Feishu, DingTalk, and WeCom webhook notifiers."""

from typing import Any, Dict
from unittest.mock import MagicMock, patch

from us_stock_news_radar.config import AppSettings
from us_stock_news_radar.notifiers import (
    WECOM_MAX_BYTES,
    dispatch_notifications,
    sign_dingtalk,
    sign_feishu,
    truncate_utf8_bytes,
)


def test_hmac_signatures() -> None:
    """Feishu and DingTalk HMAC helpers should produce non-empty signatures."""
    feishu_sig = sign_feishu("1700000000", "my_secret")
    ding_sig = sign_dingtalk("1700000000000", "my_secret")
    assert isinstance(feishu_sig, str) and len(feishu_sig) > 10
    assert isinstance(ding_sig, str) and len(ding_sig) > 10


def test_truncate_utf8_bytes_for_wecom() -> None:
    """Long Chinese text should be truncated cleanly under WeCom byte limits."""
    long_text = "美股快讯测试" * 1000
    clipped = truncate_utf8_bytes(long_text, WECOM_MAX_BYTES)
    assert len(clipped.encode("utf-8")) <= WECOM_MAX_BYTES
    assert "截断" in clipped


def test_dispatch_notifications_mocked() -> None:
    """Configured webhooks should be called with expected payloads."""
    settings = AppSettings(
        feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test",
        feishu_secret="secret1",
        dingtalk_webhook_url="https://oapi.dingtalk.com/robot/send?access_token=abc",
        dingtalk_secret="secret2",
        wecom_webhook_url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xyz",
        sec_user_agent="Test/1.0 (test@example.com)",
        llm_api_key=None,
        llm_base_url="https://api.openai.com/v1",
        llm_model="gpt-4o-mini",
    )

    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {"code": 0, "errcode": 0}

    called_urls: Dict[str, Any] = {}

    def fake_post(url: str, json: Dict[str, Any], timeout: int) -> MagicMock:
        called_urls[url] = json
        return mock_resp

    with patch("us_stock_news_radar.notifiers.requests.post", side_effect=fake_post):
        channels = dispatch_notifications("Test Title", "**Body**", settings)

    assert channels == ["feishu", "dingtalk", "wecom"]
    assert len(called_urls) == 3
