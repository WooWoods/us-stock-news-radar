"""Data models and custom exceptions for US Stock News Radar."""

from dataclasses import dataclass, field
import hashlib
from typing import List, Optional


class RadarError(Exception):
    """Base exception for US Stock News Radar."""


class SourceFetchError(RadarError):
    """Raised when a news or market data source fails critically."""


class NotifierError(RadarError):
    """Raised when sending a webhook notification fails."""


def build_item_id(source: str, url: str, title: str) -> str:
    """Build a deterministic SHA-256 identifier for a news item.

    Args:
        source: Name of the news source.
        url: Canonical article or filing URL.
        title: Headline text.

    Returns:
        A 24-character hexadecimal digest string.
    """
    normalized_url = url.strip().lower()
    normalized_title = " ".join(title.strip().lower().split())
    payload = f"{source.strip().lower()}|{normalized_url or normalized_title}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


@dataclass
class NewsItem:
    """Normalized news or SEC filing item."""

    item_id: str
    title: str
    url: str
    source: str
    published_at: str
    category: str
    matched_tickers: List[str] = field(default_factory=list)
    matched_keywords: List[str] = field(default_factory=list)
    priority: int = 3
    summary: Optional[str] = None
    zh_title: Optional[str] = None
    sentiment: Optional[str] = None
    impact: Optional[str] = None
    reason: Optional[str] = None


@dataclass
class QuoteMover:
    """Watchlist ticker exhibiting significant price movement."""

    ticker: str
    price: float
    change_pct: float
    session: str
    volume: Optional[int] = None
