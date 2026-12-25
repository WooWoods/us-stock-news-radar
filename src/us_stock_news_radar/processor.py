"""News classification, scoring, deduplication, state persistence, and AI summary."""

from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set, Tuple

import requests

from us_stock_news_radar.config import AppSettings
from us_stock_news_radar.models import NewsItem

logger = logging.getLogger(__name__)

STATE_RETENTION_DAYS = 7


def filter_recent_items(items: List[NewsItem], max_age_hours: float) -> List[NewsItem]:
    """Drop items published earlier than max_age_hours ago.

    Args:
        items: Raw NewsItem list.
        max_age_hours: Maximum allowed age in hours.

    Returns:
        Items whose published_at is within the age window (unparseable kept).
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
    kept: List[NewsItem] = []
    for item in items:
        try:
            ts = datetime.fromisoformat(item.published_at.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
        except ValueError:
            kept.append(item)
            continue
        if ts >= cutoff:
            kept.append(item)
    return kept


class StateStore:
    """Persists seen item IDs to prevent duplicate alerts across workflow runs."""

    def __init__(self, state_path: Path) -> None:
        """Initialize the store with a JSON file path.

        Args:
            state_path: Path to the JSON state file.
        """
        self.state_path = state_path
        self._seen: Dict[str, str] = {}
        self.load()

    def load(self) -> None:
        """Load and prune existing state from disk."""
        if not self.state_path.exists():
            self._seen = {}
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._seen = {
                    str(k): str(v) for k, v in raw.items() if isinstance(v, str)
                }
            else:
                self._seen = {}
        except (OSError, ValueError) as exc:
            logger.warning("Failed to load state file %s: %s", self.state_path, exc)
            self._seen = {}
        self._prune_expired()

    def _prune_expired(self) -> None:
        """Remove entries older than STATE_RETENTION_DAYS."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=STATE_RETENTION_DAYS)
        kept: Dict[str, str] = {}
        for item_id, ts_str in self._seen.items():
            try:
                ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                if ts >= cutoff:
                    kept[item_id] = ts_str
            except ValueError:
                continue
        self._seen = kept

    def is_seen(self, item_id: str) -> bool:
        """Check whether an item ID has already been processed."""
        return item_id in self._seen

    def mark_seen(self, items: List[NewsItem]) -> None:
        """Mark items as seen using the current UTC timestamp."""
        now_iso = datetime.now(timezone.utc).isoformat()
        for item in items:
            self._seen[item.item_id] = now_iso

    def save(self) -> None:
        """Persist seen IDs to disk."""
        self._prune_expired()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(self._seen, indent=2, sort_keys=True),
            encoding="utf-8",
        )


def _compile_watchlist_patterns(
    watchlist_cfg: Dict[str, Any],
) -> Tuple[Dict[str, re.Pattern[str]], Dict[str, List[re.Pattern[str]]]]:
    """Build regex patterns for tickers (case-sensitive) and aliases."""
    ticker_patterns: Dict[str, re.Pattern[str]] = {}
    alias_patterns: Dict[str, List[re.Pattern[str]]] = {}

    for raw_ticker, meta in watchlist_cfg.items():
        ticker = str(raw_ticker).upper()
        ticker_patterns[ticker] = re.compile(rf"(?<![A-Za-z]){re.escape(ticker)}(?![A-Za-z])")
        aliases: List[str] = []
        if isinstance(meta, dict):
            aliases = [str(a) for a in meta.get("aliases", []) if str(a).strip()]
        alias_patterns[ticker] = [
            re.compile(rf"\b{re.escape(alias)}\b", re.IGNORECASE) for alias in aliases
        ]
    return ticker_patterns, alias_patterns


def _compile_keyword_patterns(
    keywords_cfg: Dict[str, Any],
) -> Dict[str, List[Tuple[str, re.Pattern[str]]]]:
    """Build regex patterns for categorized catalyst keywords."""
    compiled: Dict[str, List[Tuple[str, re.Pattern[str]]]] = {}
    for group_name, words in keywords_cfg.items():
        if not isinstance(words, list):
            continue
        group_patterns: List[Tuple[str, re.Pattern[str]]] = []
        for word in words:
            text = str(word).strip()
            if text:
                group_patterns.append(
                    (text, re.compile(rf"\b{re.escape(text)}\b", re.IGNORECASE))
                )
        compiled[str(group_name)] = group_patterns
    return compiled


def classify_and_score(
    items: List[NewsItem],
    config: Dict[str, Any],
) -> List[NewsItem]:
    """Match tickers/aliases/catalysts, assign priorities, and deduplicate items.

    Args:
        items: Raw NewsItem list from fetchers.
        config: Parsed YAML configuration dictionary.

    Returns:
        Deduplicated and priority-sorted list of NewsItem instances.
    """
    watchlist_cfg = config.get("watchlist", {})
    keywords_cfg = config.get("catalyst_keywords", {})
    ticker_patterns, alias_patterns = _compile_watchlist_patterns(watchlist_cfg)
    keyword_patterns = _compile_keyword_patterns(keywords_cfg)

    deduped: Dict[str, NewsItem] = {}
    seen_titles: Set[str] = set()

    for item in items:
        norm_title = " ".join(item.title.lower().split())
        if item.item_id in deduped or norm_title in seen_titles:
            continue

        search_text = f"{item.title} {item.summary or ''}"
        matched_tickers: Set[str] = set(item.matched_tickers)

        for ticker, pattern in ticker_patterns.items():
            if pattern.search(search_text):
                matched_tickers.add(ticker)
        for ticker, patterns in alias_patterns.items():
            if any(p.search(search_text) for p in patterns):
                matched_tickers.add(ticker)

        matched_keywords: List[str] = []
        matched_groups: Set[str] = set()
        for group_name, kw_list in keyword_patterns.items():
            for kw_text, kw_pat in kw_list:
                if kw_pat.search(search_text):
                    matched_keywords.append(kw_text)
                    matched_groups.add(group_name)

        has_watchlist = bool(matched_tickers)
        high_catalyst = bool(
            matched_groups.intersection({"contract", "ma", "regulatory", "dilution_risk"})
        )

        if has_watchlist and (item.category == "sec_8k" or matched_keywords):
            priority = 1
        elif has_watchlist or (high_catalyst and item.category != "sec_8k"):
            priority = 2
        elif item.source in ("FinancialJuice", "CNBC", "MarketWatch"):
            priority = 2 if matched_keywords else 3
        else:
            priority = 3

        if item.category == "sec_8k" and not has_watchlist:
            # Skip non-watchlist generic 8-K filings unless they hit major catalyst keywords
            if not high_catalyst:
                continue

        category = item.category
        if has_watchlist and category != "sec_8k":
            category = "watchlist"
        elif high_catalyst and category not in ("sec_8k", "watchlist"):
            category = "market_catalyst"

        item.matched_tickers = sorted(matched_tickers)
        item.matched_keywords = list(dict.fromkeys(matched_keywords))
        item.priority = priority
        item.category = category

        deduped[item.item_id] = item
        seen_titles.add(norm_title)

    result = list(deduped.values())
    result.sort(key=lambda x: (x.priority, x.published_at), reverse=False)
    # Within same priority, sort newest first
    result.sort(key=lambda x: x.published_at, reverse=True)
    result.sort(key=lambda x: x.priority)
    return result


VALID_SENTIMENTS = {"bullish", "bearish", "neutral", "mixed"}
VALID_IMPACTS = {"high", "medium", "low"}
TICKER_RE = re.compile(r"^[A-Z]{1,5}$")


def _extract_json_payload(raw_text: str) -> Dict[str, Any]:
    """Parse JSON from raw LLM output, stripping optional Markdown fences."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("LLM JSON response must be an object.")
    return data


def _select_items_for_llm(items: List[NewsItem], max_items: int) -> List[NewsItem]:
    """Select top priority items for batched LLM analysis."""
    selected: List[NewsItem] = [i for i in items if i.priority <= 2][:max_items]
    if len(selected) < max_items:
        seen_ids = {i.item_id for i in selected}
        for item in items:
            if item.item_id not in seen_ids:
                selected.append(item)
                seen_ids.add(item.item_id)
            if len(selected) >= max_items:
                break
    return selected


def analyze_items_with_llm(
    items: List[NewsItem],
    settings: AppSettings,
    max_items: int = 12,
) -> Optional[str]:
    """Analyze news items via an OpenAI-compatible API and enrich them in-place.

    Args:
        items: Prioritized NewsItem list.
        settings: Runtime settings containing LLM base_url, api_key, and model.
        max_items: Maximum number of top items to send in one batch.

    Returns:
        Overall Chinese market overview string, or None if unconfigured/failed.
    """
    if not settings.llm_api_key or not items:
        return None

    target_items = _select_items_for_llm(items, max_items)
    payload_lines = [
        f"[{idx}] source={item.source} | tickers={','.join(item.matched_tickers) or 'N/A'} "
        f"| title={item.title}"
        + (f" | summary={item.summary[:160]}" if item.summary else "")
        for idx, item in enumerate(target_items)
    ]

    system_prompt = (
        "你是美股事件驱动交易分析师。请对给定美股新闻进行逐条利多/利空研判。\n"
        "判断纪律：\n"
        "1. 区分 IDIQ 框架合同上限（ceiling）与确定性锁定订单，后者利多确定性更高；\n"
        "2. 增发配股（offering / ATM / registered direct / convertible notes）与撤回指引、集体诉讼一律标为 bearish 且 impact=high；\n"
        "3. 监管批准（FDA/FAA/FCC/NDAA）与并购要约达标按实质进展判断；\n"
        "4. 如果新闻本身已明确提及受影响的美股代码（1-5位大写字母），补充到 tickers 中；无明确个股则留空列表。\n"
        "严格返回 JSON 对象，不要输出任何额外解释：\n"
        '{"overview": "1-2句中文整体盘面/催化总结", '
        '"items": [{"index": 0, "tickers": ["ONDS"], '
        '"sentiment": "bullish|bearish|neutral|mixed", '
        '"impact": "high|medium|low", '
        '"zh_title": "不超过28字的中文精准标题", '
        '"reason": "不超过45字的一句话交易逻辑或风险提示"}]}'
    )

    headers = {
        "Authorization": f"Bearer {settings.llm_api_key}",
        "Content-Type": "application/json",
    }
    base_body: Dict[str, Any] = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "\n".join(payload_lines)},
        ],
        "temperature": 0.1,
        "max_tokens": 4000,
    }

    url = f"{settings.llm_base_url}/chat/completions"

    try:
        resp = requests.post(
            url,
            headers=headers,
            json={**base_body, "response_format": {"type": "json_object"}},
            timeout=90,
        )
        if resp.status_code == 400:
            resp = requests.post(url, headers=headers, json=base_body, timeout=90)
        resp.raise_for_status()

        content = resp.json()["choices"][0]["message"]["content"]
        parsed = _extract_json_payload(content)

        for entry in parsed.get("items", []):
            if not isinstance(entry, dict):
                continue
            idx = entry.get("index")
            if not isinstance(idx, int) or idx < 0 or idx >= len(target_items):
                continue
            item = target_items[idx]

            sentiment = str(entry.get("sentiment", "")).strip().lower()
            if sentiment in VALID_SENTIMENTS:
                item.sentiment = sentiment

            impact = str(entry.get("impact", "")).strip().lower()
            if impact in VALID_IMPACTS:
                item.impact = impact

            zh_title = str(entry.get("zh_title", "")).strip()
            if zh_title:
                item.zh_title = zh_title

            reason = str(entry.get("reason", "")).strip()
            if reason:
                item.reason = reason

            extra_tickers = entry.get("tickers", [])
            if isinstance(extra_tickers, list):
                merged = set(item.matched_tickers)
                for raw_t in extra_tickers:
                    t = str(raw_t).strip().upper()
                    if TICKER_RE.match(t):
                        merged.add(t)
                item.matched_tickers = sorted(merged)

        overview = str(parsed.get("overview", "")).strip()
        return overview or None
    except Exception as exc:
        logger.warning("LLM analysis skipped due to error: %s", exc)
        return None
