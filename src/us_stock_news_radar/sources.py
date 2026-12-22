"""News, SEC 8-K, and quote mover fetchers for US Stock News Radar."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus
import xml.etree.ElementTree as ET

import requests

from us_stock_news_radar.models import NewsItem, QuoteMover, build_item_id

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SEC = 12
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}
CIK_PATTERN = re.compile(r"\((\d{10})\)")
TICKER_CACHE_TTL_SEC = 86400


def create_http_session(user_agent: str) -> requests.Session:
    """Create a configured requests session.

    Args:
        user_agent: Compliant User-Agent header string (required by SEC EDGAR).

    Returns:
        Configured requests.Session instance.
    """
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": user_agent,
            "Accept": "application/atom+xml, application/rss+xml, application/xml, "
            "application/json, text/xml, */*",
        }
    )
    return session


def _normalize_timestamp(raw_ts: Optional[str]) -> str:
    """Convert RFC-2822 or ISO-8601 timestamp into UTC ISO-8601 string."""
    if not raw_ts:
        return datetime.now(timezone.utc).isoformat()
    text = raw_ts.strip()
    try:
        parsed = parsedate_to_datetime(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        pass

    try:
        iso_text = text.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(iso_text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()
    except ValueError:
        return datetime.now(timezone.utc).isoformat()


def _strip_html(text: Optional[str]) -> str:
    """Strip basic HTML tags and collapse whitespace."""
    if not text:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", text)
    return " ".join(cleaned.split())


def parse_rss_items(
    xml_text: str,
    source_name: str,
    default_category: str = "market",
    max_items: int = 40,
) -> List[NewsItem]:
    """Parse standard RSS 2.0 XML into NewsItem objects.

    Args:
        xml_text: Raw XML string from an RSS feed.
        source_name: Display name for the source.
        default_category: Default category assigned before classification.
        max_items: Maximum number of items to return from the feed.

    Returns:
        List of parsed NewsItem instances.
    """
    items: List[NewsItem] = []
    root = ET.fromstring(xml_text)
    for entry in root.findall(".//item")[:max_items]:
        title = (entry.findtext("title") or "").strip()
        link = (entry.findtext("link") or "").strip()
        if not title:
            continue
        pub_date = (
            entry.findtext("pubDate")
            or entry.findtext("{http://purl.org/dc/elements/1.1/}date")
        )
        desc = _strip_html(entry.findtext("description"))
        items.append(
            NewsItem(
                item_id=build_item_id(source_name, link, title),
                title=title,
                url=link,
                source=source_name,
                published_at=_normalize_timestamp(pub_date),
                category=default_category,
                summary=desc[:280] if desc else None,
            )
        )
    return items


def parse_sec_8k_atom(
    xml_text: str,
    cik_to_ticker: Dict[str, str],
    max_items: int = 100,
) -> List[NewsItem]:
    """Parse SEC EDGAR current 8-K Atom feed into NewsItem objects.

    Args:
        xml_text: Raw Atom XML string from SEC EDGAR.
        cik_to_ticker: Mapping of 10-digit zero-padded CIK strings to tickers.
        max_items: Maximum entries to parse.

    Returns:
        List of parsed SEC 8-K NewsItem instances.
    """
    items: List[NewsItem] = []
    root = ET.fromstring(xml_text)
    for entry in root.findall("atom:entry", ATOM_NS)[:max_items]:
        raw_title = (entry.findtext("atom:title", default="", namespaces=ATOM_NS)).strip()
        if not raw_title:
            continue

        link_el = entry.find("atom:link", ATOM_NS)
        link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
        updated = entry.findtext("atom:updated", default="", namespaces=ATOM_NS)
        summary_raw = entry.findtext("atom:summary", default="", namespaces=ATOM_NS)

        matched_tickers: List[str] = []
        cik_match = CIK_PATTERN.search(raw_title)
        display_title = raw_title
        if cik_match:
            cik_str = cik_match.group(1)
            ticker = cik_to_ticker.get(cik_str)
            if ticker:
                matched_tickers.append(ticker)
                display_title = f"[{ticker}] {raw_title}"

        items.append(
            NewsItem(
                item_id=build_item_id("SEC 8-K", link, raw_title),
                title=display_title,
                url=link,
                source="SEC 8-K",
                published_at=_normalize_timestamp(updated),
                category="sec_8k",
                matched_tickers=matched_tickers,
                summary=_strip_html(summary_raw)[:280] if summary_raw else None,
            )
        )
    return items


def load_sec_cik_map(
    session: requests.Session,
    tickers_url: str,
    cache_dir: Path,
) -> Dict[str, str]:
    """Load SEC CIK-to-ticker mapping with a 24-hour local cache.

    Args:
        session: Configured requests session.
        tickers_url: SEC company_tickers.json URL.
        cache_dir: Directory to store cached JSON.

    Returns:
        Dictionary mapping 10-digit zero-padded CIK strings to uppercase tickers.
    """
    cache_file = cache_dir / "sec_company_tickers.json"
    if cache_file.exists():
        age = datetime.now(timezone.utc).timestamp() - cache_file.stat().st_mtime
        if age < TICKER_CACHE_TTL_SEC:
            try:
                raw = json.loads(cache_file.read_text(encoding="utf-8"))
                return _extract_cik_map(raw)
            except (OSError, ValueError):
                pass

    try:
        resp = session.get(tickers_url, timeout=DEFAULT_TIMEOUT_SEC)
        resp.raise_for_status()
        raw = resp.json()
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(raw), encoding="utf-8")
        return _extract_cik_map(raw)
    except Exception as exc:
        logger.warning("Failed to fetch SEC company_tickers.json: %s", exc)
        if cache_file.exists():
            try:
                return _extract_cik_map(
                    json.loads(cache_file.read_text(encoding="utf-8"))
                )
            except (OSError, ValueError):
                pass
        return {}


def _extract_cik_map(raw_json: Any) -> Dict[str, str]:
    """Convert SEC company_tickers JSON into {cik_10digit: ticker}."""
    mapping: Dict[str, str] = {}
    if not isinstance(raw_json, dict):
        return mapping
    for entry in raw_json.values():
        if not isinstance(entry, dict):
            continue
        cik_val = entry.get("cik_str")
        ticker = entry.get("ticker")
        if cik_val is not None and isinstance(ticker, str) and ticker.strip():
            mapping[str(cik_val).zfill(10)] = ticker.strip().upper()
    return mapping


def _safe_fetch_text(session: requests.Session, url: str, name: str) -> Optional[str]:
    """Fetch URL text safely, logging warnings on failure."""
    try:
        resp = session.get(url, timeout=DEFAULT_TIMEOUT_SEC)
        resp.raise_for_status()
        return resp.text
    except Exception as exc:
        logger.warning("Source '%s' fetch failed (%s): %s", name, url, exc)
        return None


def fetch_all_sources(
    config: Dict[str, Any],
    user_agent: str,
    state_dir: Path,
) -> List[NewsItem]:
    """Fetch news items from all enabled sources in config.

    Args:
        config: Parsed watchlist/sources YAML dictionary.
        user_agent: HTTP User-Agent string.
        state_dir: Directory used for caching SEC ticker maps.

    Returns:
        Combined list of raw NewsItem objects from all active sources.
    """
    session = create_http_session(user_agent)
    sources_cfg = config.get("sources", {})
    watchlist_cfg = config.get("watchlist", {})
    watchlist_tickers = [str(t).upper() for t in watchlist_cfg.keys()]

    collected: List[NewsItem] = []

    sec_cfg = sources_cfg.get("sec_8k", {})
    if sec_cfg.get("enabled", True):
        cik_map = load_sec_cik_map(
            session,
            sec_cfg.get("tickers_url", "https://www.sec.gov/files/company_tickers.json"),
            state_dir,
        )
        xml_text = _safe_fetch_text(
            session,
            sec_cfg.get(
                "feed_url",
                "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&owner=include&count=100&output=atom",
            ),
            "SEC 8-K",
        )
        if xml_text:
            try:
                collected.extend(parse_sec_8k_atom(xml_text, cik_map))
            except ET.ParseError as exc:
                logger.warning("Failed to parse SEC 8-K XML: %s", exc)

    yahoo_cfg = sources_cfg.get("yahoo_watchlist", {})
    if yahoo_cfg.get("enabled", True) and watchlist_tickers:
        template = yahoo_cfg.get(
            "url_template",
            "https://feeds.finance.yahoo.com/rss/2.0/headline?s={tickers}&region=US&lang=en-US",
        )
        for idx in range(0, len(watchlist_tickers), 10):
            batch = ",".join(watchlist_tickers[idx : idx + 10])
            url = template.format(tickers=batch)
            xml_text = _safe_fetch_text(session, url, f"Yahoo RSS ({batch})")
            if xml_text:
                try:
                    collected.extend(
                        parse_rss_items(
                            xml_text, "Yahoo Finance", default_category="watchlist"
                        )
                    )
                except ET.ParseError as exc:
                    logger.warning("Failed to parse Yahoo RSS XML: %s", exc)

    rss_sources = [
        ("prnewswire", "PR Newswire", "market_catalyst"),
        ("financialjuice", "FinancialJuice", "macro"),
        ("marketwatch", "MarketWatch", "macro"),
        ("cnbc", "CNBC", "macro"),
    ]
    for key, label, category in rss_sources:
        cfg = sources_cfg.get(key, {})
        if not cfg.get("enabled", True):
            continue
        feed_url = cfg.get("feed_url")
        if not feed_url:
            continue
        xml_text = _safe_fetch_text(session, feed_url, label)
        if xml_text:
            try:
                collected.extend(
                    parse_rss_items(xml_text, label, default_category=category)
                )
            except ET.ParseError as exc:
                logger.warning("Failed to parse %s RSS XML: %s", label, exc)

    gnews_cfg = sources_cfg.get("google_news", {})
    if gnews_cfg.get("enabled", True):
        queries: List[str] = []
        dod_query = gnews_cfg.get("dod_query")
        if dod_query:
            queries.append(str(dod_query))
        alias_terms: List[str] = []
        for meta in watchlist_cfg.values():
            if isinstance(meta, dict):
                for alias in meta.get("aliases", []):
                    alias_terms.append(f'"{alias}"')
        if alias_terms:
            queries.append(f"({' OR '.join(alias_terms[:12])}) when:2d")

        for q in queries:
            url = (
                "https://news.google.com/rss/search?"
                f"q={quote_plus(q)}&hl=en-US&gl=US&ceid=US:en"
            )
            xml_text = _safe_fetch_text(session, url, "Google News RSS")
            if xml_text:
                try:
                    collected.extend(
                        parse_rss_items(
                            xml_text,
                            "Google News",
                            default_category="market_catalyst",
                            max_items=20,
                        )
                    )
                except ET.ParseError as exc:
                    logger.warning("Failed to parse Google News RSS XML: %s", exc)

    return collected


def fetch_watchlist_quotes(
    watchlist_tickers: List[str],
    threshold_pct: float = 5.0,
) -> List[QuoteMover]:
    """Fetch pre-market, regular, or post-market movers for watchlist tickers.

    Degrades gracefully if yfinance is unavailable or blocked.

    Args:
        watchlist_tickers: List of ticker symbols to inspect.
        threshold_pct: Minimum absolute percentage change to flag as a mover.

    Returns:
        List of QuoteMover objects sorted by absolute percentage change descending.
    """
    if not watchlist_tickers:
        return []

    try:
        import yfinance as yf  # type: ignore
    except ImportError:
        logger.info("yfinance not installed; skipping quote mover check.")
        return []

    movers: List[QuoteMover] = []
    for symbol in watchlist_tickers:
        try:
            ticker_obj = yf.Ticker(symbol)
            info = ticker_obj.fast_info
            prev_close = getattr(info, "previous_close", None)
            last_price = getattr(info, "last_price", None)
            if not prev_close or not last_price or prev_close <= 0:
                continue

            change_pct = ((float(last_price) - float(prev_close)) / float(prev_close)) * 100.0
            session_label = "regular"

            full_info = getattr(ticker_obj, "info", None) or {}
            pre_price = full_info.get("preMarketPrice")
            pre_pct = full_info.get("preMarketChangePercent")
            if pre_price and pre_pct is not None:
                last_price = float(pre_price)
                change_pct = float(pre_pct) * 100.0 if abs(float(pre_pct)) < 1.5 else float(pre_pct)
                session_label = "premarket"

            if abs(change_pct) >= threshold_pct:
                movers.append(
                    QuoteMover(
                        ticker=symbol,
                        price=round(float(last_price), 2),
                        change_pct=round(change_pct, 2),
                        session=session_label,
                    )
                )
        except Exception as exc:
            logger.debug("Quote check skipped for %s: %s", symbol, exc)

    movers.sort(key=lambda m: abs(m.change_pct), reverse=True)
    return movers
