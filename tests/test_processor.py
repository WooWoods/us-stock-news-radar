"""Unit tests for news classification, scoring, deduplication, and StateStore."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from us_stock_news_radar.config import AppSettings
from us_stock_news_radar.formatter import format_daily_brief, format_realtime_alert
from us_stock_news_radar.models import NewsItem, build_item_id
from us_stock_news_radar.processor import (
    StateStore,
    analyze_items_with_llm,
    classify_and_score,
)


SAMPLE_CONFIG = {
    "watchlist": {
        "RCAT": {
            "name": "Red Cat Holdings",
            "aliases": ["Red Cat", "Teal Drones", "Steyr Motors"],
        },
        "ONDS": {
            "name": "Ondas Holdings",
            "aliases": ["Ondas", "DZYNE Technologies", "Cyberhawk"],
        },
    },
    "catalyst_keywords": {
        "contract": ["contract", "IDIQ", "U.S. Army"],
        "ma": ["tender offer", "acceptance threshold"],
        "dilution_risk": ["ATM offering"],
    },
}


def test_alias_and_catalyst_priority_scoring() -> None:
    """Subsidiary alias + catalyst keyword should elevate item to Priority 1."""
    items = [
        NewsItem(
            item_id=build_item_id("PR", "https://example.com/1", "DZYNE Army Contract"),
            title="DZYNE Technologies wins $500M U.S. Army IDIQ contract",
            url="https://example.com/1",
            source="PR Newswire",
            published_at="2026-12-21T10:00:00+00:00",
            category="market_catalyst",
        ),
        NewsItem(
            item_id=build_item_id("SEC 8-K", "https://sec.gov/8k/2", "8-K RCAT"),
            title="[RCAT] 8-K - Red Cat Holdings",
            url="https://sec.gov/8k/2",
            source="SEC 8-K",
            published_at="2026-12-21T09:00:00+00:00",
            category="sec_8k",
            matched_tickers=["RCAT"],
        ),
        NewsItem(
            item_id=build_item_id("SEC 8-K", "https://sec.gov/8k/3", "8-K Random"),
            title="8-K - Unrelated Corp (0001234567)",
            url="https://sec.gov/8k/3",
            source="SEC 8-K",
            published_at="2026-12-21T08:00:00+00:00",
            category="sec_8k",
        ),
    ]

    scored = classify_and_score(items, SAMPLE_CONFIG)
    assert len(scored) == 2
    assert scored[0].matched_tickers == ["ONDS"]
    assert scored[0].priority == 1
    assert "IDIQ" in scored[0].matched_keywords
    assert scored[1].matched_tickers == ["RCAT"]
    assert scored[1].priority == 1


def test_deduplication_by_title() -> None:
    """Duplicate headlines across sources should be deduplicated."""
    title = "Steyr Motors tender offer reaches 50% acceptance threshold"
    items = [
        NewsItem(
            item_id=build_item_id("Yahoo", "https://yahoo.com/a", title),
            title=title,
            url="https://yahoo.com/a",
            source="Yahoo Finance",
            published_at="2026-12-21T07:00:00+00:00",
            category="watchlist",
        ),
        NewsItem(
            item_id=build_item_id("CNBC", "https://cnbc.com/a", title),
            title=title,
            url="https://cnbc.com/a",
            source="CNBC",
            published_at="2026-12-21T07:05:00+00:00",
            category="macro",
        ),
    ]

    scored = classify_and_score(items, SAMPLE_CONFIG)
    assert len(scored) == 1
    assert scored[0].matched_tickers == ["RCAT"]
    assert scored[0].priority == 1


def test_state_store_persistence_and_pruning(tmp_path: Path) -> None:
    """StateStore should persist new IDs and prune entries older than 7 days."""
    state_file = tmp_path / "seen.json"
    old_ts = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    fresh_ts = datetime.now(timezone.utc).isoformat()
    state_file.write_text(
        json.dumps({"old_id": old_ts, "fresh_id": fresh_ts}),
        encoding="utf-8",
    )

    store = StateStore(state_file)
    assert not store.is_seen("old_id")
    assert store.is_seen("fresh_id")

    new_item = NewsItem(
        item_id="new_id_123",
        title="Test",
        url="https://example.com",
        source="CNBC",
        published_at=fresh_ts,
        category="macro",
    )
    store.mark_seen([new_item])
    store.save()

    reloaded = StateStore(state_file)
    assert reloaded.is_seen("fresh_id")
    assert reloaded.is_seen("new_id_123")
    assert not reloaded.is_seen("old_id")


def _make_llm_settings(api_key: str = "test-key") -> AppSettings:
    """Create minimal AppSettings for LLM tests."""
    return AppSettings(
        feishu_webhook_url=None,
        feishu_secret=None,
        dingtalk_webhook_url=None,
        dingtalk_secret=None,
        wecom_webhook_url=None,
        sec_user_agent="Test/1.0 (contact@example.com)",
        llm_api_key=api_key,
        llm_base_url="https://api.example.com/v1",
        llm_model="test-model",
    )


def test_analyze_items_with_llm_and_format() -> None:
    """LLM analysis should enrich NewsItem fields and render structured badges."""
    items = [
        NewsItem(
            item_id="id1",
            title="DZYNE wins $500M U.S. Army counter-drone IDIQ contract",
            url="https://example.com/1",
            source="PR Newswire",
            published_at="2026-12-22T01:00:00+00:00",
            category="watchlist",
            matched_tickers=["ONDS"],
            priority=1,
        ),
        NewsItem(
            item_id="id2",
            title="SmallCap Corp announces $50M registered direct offering",
            url="https://example.com/2",
            source="SEC 8-K",
            published_at="2026-12-22T01:05:00+00:00",
            category="market_catalyst",
            priority=2,
        ),
    ]

    llm_json = {
        "overview": "军工反无人机订单落地利多板块，小盘增发需防范稀释。",
        "items": [
            {
                "index": 0,
                "tickers": ["ONDS"],
                "sentiment": "bullish",
                "impact": "high",
                "zh_title": "ONDS 子公司获美陆军最高5亿美元反无人机合同",
                "reason": "获军方背书，但属 IDIQ 框架上限，需盯后续任务订单兑现。",
            },
            {
                "index": 1,
                "tickers": ["SMLP"],
                "sentiment": "bearish",
                "impact": "high",
                "zh_title": "SMLP 宣布 5000 万美元直接增发募资",
                "reason": "折价增发直接稀释现有股权，短期承压明显。",
            },
        ],
    }

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        "choices": [
            {"message": {"content": "```json\n" + json.dumps(llm_json) + "\n```"}}
        ]
    }

    with patch("us_stock_news_radar.processor.requests.post", return_value=mock_resp):
        overview = analyze_items_with_llm(items, _make_llm_settings())

    assert overview == "军工反无人机订单落地利多板块，小盘增发需防范稀释。"
    assert items[0].sentiment == "bullish"
    assert items[0].impact == "high"
    assert items[1].matched_tickers == ["SMLP"]

    _, daily_md = format_daily_brief(items, [], ai_summary=overview)
    assert "🟢 重大利多" in daily_md
    assert "🔴 重大利空" in daily_md
    assert "逻辑：获军方背书" in daily_md

    _, alert_md = format_realtime_alert(items, [], ai_summary=overview)
    assert "**AI 核心研判**" in alert_md
    assert "🟢 重大利多" in alert_md


def test_analyze_items_with_llm_400_retry_and_graceful_fallback() -> None:
    """Should retry without response_format on 400 and degrade cleanly on failure."""
    item = NewsItem(
        item_id="id3",
        title="Test headline",
        url="https://example.com/3",
        source="CNBC",
        published_at="2026-12-22T01:00:00+00:00",
        category="macro",
        priority=2,
    )

    resp_400 = MagicMock()
    resp_400.status_code = 400
    resp_ok = MagicMock()
    resp_ok.status_code = 200
    resp_ok.raise_for_status.return_value = None
    resp_ok.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "overview": "市场中性。",
                            "items": [
                                {
                                    "index": 0,
                                    "tickers": [],
                                    "sentiment": "neutral",
                                    "impact": "low",
                                    "zh_title": "测试标题",
                                    "reason": "无实质基本面影响。",
                                }
                            ],
                        }
                    )
                }
            }
        ]
    }

    with patch(
        "us_stock_news_radar.processor.requests.post", side_effect=[resp_400, resp_ok]
    ) as mock_post:
        overview = analyze_items_with_llm([item], _make_llm_settings())

    assert mock_post.call_count == 2
    assert overview == "市场中性。"
    assert item.sentiment == "neutral"

    with patch(
        "us_stock_news_radar.processor.requests.post",
        side_effect=RuntimeError("network down"),
    ):
        assert analyze_items_with_llm([item], _make_llm_settings()) is None
