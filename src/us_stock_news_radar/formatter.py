"""Markdown message formatters for Daily Brief and Real-Time Alerts."""

from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

from us_stock_news_radar.models import NewsItem, QuoteMover

BJT_TZ = timezone(timedelta(hours=8))
FRESHNESS_LEGEND = (
    "<font color='grey'>新鲜度：🚨 2h内重磅 · 🔥 2h内 · ⚡ 2-8h · "
    "🕒 8-24h · 💤 超过1天</font>"
)


def format_bjt_time(dt: Optional[datetime] = None) -> str:
    """Format a datetime into Beijing Time string (YYYY-MM-DD HH:MM)."""
    target = dt or datetime.now(timezone.utc)
    return target.astimezone(BJT_TZ).strftime("%Y-%m-%d %H:%M")


def _sentiment_badge(
    sentiment: Optional[str],
    impact: Optional[str],
) -> Optional[str]:
    """Return a concise Chinese sentiment badge for LLM-enriched items."""
    if not sentiment:
        return None
    if sentiment == "bullish":
        return "🟢 重大利多" if impact == "high" else "🟢 利多"
    if sentiment == "bearish":
        return "🔴 重大利空" if impact == "high" else "🔴 利空"
    if sentiment == "mixed":
        return "🟡 多空交织"
    if sentiment == "neutral":
        return "⚪ 中性"
    return None


def _format_age(hours: float) -> str:
    """Return a short Chinese relative-age string."""
    if hours < 1:
        return f"{max(1, int(hours * 60))}分钟前"
    if hours < 24:
        return f"{int(hours)}小时前"
    return f"{int(hours // 24)}天前"


def _freshness_badge(item: NewsItem, now: Optional[datetime] = None) -> str:
    """Return a freshness marker combining news age and price impact.

    Tiers:
        🚨 <=2h and high impact (or P1)  -> red, most price-sensitive
        🔥 <=2h
        ⚡ 2-8h
        🕒 8-24h
        💤 >24h                          -> grey, stale

    Args:
        item: NewsItem with ISO-8601 published_at.
        now: Optional reference time (UTC) for testing.

    Returns:
        Markdown freshness marker, or empty string if timestamp is invalid.
    """
    try:
        ts = datetime.fromisoformat(item.published_at.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    hours = max(0.0, ((now or datetime.now(timezone.utc)) - ts).total_seconds() / 3600)
    age = _format_age(hours)
    high_impact = item.impact == "high" or item.priority == 1

    if hours <= 2 and high_impact:
        return f"<font color='red'>🚨 **{age}**</font>"
    if hours <= 2:
        return f"🔥 **{age}**"
    if hours <= 8:
        return f"⚡ {age}"
    if hours <= 24:
        return f"🕒 {age}"
    return f"<font color='grey'>💤 {age}</font>"


def _format_item_line(item: NewsItem) -> str:
    """Format a single NewsItem as a concise Markdown bullet."""
    fresh = _freshness_badge(item)
    fresh_part = f" {fresh}" if fresh else ""
    badge = _sentiment_badge(item.sentiment, item.impact)
    if badge or item.zh_title:
        header_parts: List[str] = []
        if badge:
            header_parts.append(badge)
        if item.matched_tickers:
            header_parts.append("**" + "/".join(item.matched_tickers) + "**")
        prefix = f"{' | '.join(header_parts)} — " if header_parts else ""
        headline = item.zh_title or item.title
        link_part = f"[{headline}]({item.url})" if item.url else headline
        line = f"- {prefix}{link_part} *({item.source})*{fresh_part}"
        if item.reason:
            line += f"\n  > 逻辑：{item.reason}"
        return line

    tags: List[str] = []
    if item.matched_tickers:
        tags.append("**" + "/".join(item.matched_tickers) + "**")
    if item.matched_keywords:
        tags.append("`" + ", ".join(item.matched_keywords[:3]) + "`")
    prefix = f"[{' | '.join(tags)}] " if tags else ""
    if item.url:
        return f"- {prefix}[{item.title}]({item.url}) *({item.source})*{fresh_part}"
    return f"- {prefix}{item.title} *({item.source})*{fresh_part}"


def format_daily_brief(
    items: List[NewsItem],
    movers: List[QuoteMover],
    ai_summary: Optional[str] = None,
    run_time_bjt: Optional[str] = None,
) -> Tuple[str, str]:
    """Build the Daily Brief title and Markdown body.

    Args:
        items: Classified and prioritized NewsItem list.
        movers: Watchlist QuoteMover list.
        ai_summary: Optional LLM-generated Chinese summary.
        run_time_bjt: Optional timestamp string in Beijing Time.

    Returns:
        Tuple of (title, markdown_body).
    """
    ts = run_time_bjt or format_bjt_time()
    title = f"美股情报日报 ({ts} BJT)"
    sections: List[str] = [f"### {title}\n"]

    if ai_summary:
        sections.append(f"**AI 核心提炼**\n{ai_summary}\n")

    if movers:
        mover_lines = ["**自选股价格异动**"]
        for m in movers:
            sign = "+" if m.change_pct >= 0 else ""
            mover_lines.append(
                f"- **{m.ticker}**: ${m.price:.2f} ({sign}{m.change_pct:.2f}%, {m.session})"
            )
        sections.append("\n".join(mover_lines) + "\n")

    watchlist_items = [
        i for i in items if i.matched_tickers or i.category in ("watchlist", "sec_8k")
    ][:10]
    if watchlist_items:
        lines = ["**自选股与子公司重点新闻 (含 SEC 8-K)**"]
        lines.extend(_format_item_line(i) for i in watchlist_items)
        sections.append("\n".join(lines) + "\n")

    catalyst_items = [
        i
        for i in items
        if i.category == "market_catalyst" and i not in watchlist_items
    ][:8]
    if catalyst_items:
        lines = ["**全市场重大催化 (合同 / 并购 / 监管 / 增发)**"]
        lines.extend(_format_item_line(i) for i in catalyst_items)
        sections.append("\n".join(lines) + "\n")

    macro_items = [
        i
        for i in items
        if i.category == "macro"
        and i not in watchlist_items
        and i not in catalyst_items
    ][:8]
    if macro_items:
        lines = ["**美股宏观与市场头条**"]
        lines.extend(_format_item_line(i) for i in macro_items)
        sections.append("\n".join(lines) + "\n")

    if len(sections) == 1:
        sections.append("本时段暂无新增重点新闻。")

    sections.append(FRESHNESS_LEGEND)

    return title, "\n".join(sections).strip()


def format_realtime_alert(
    new_items: List[NewsItem],
    movers: List[QuoteMover],
    ai_summary: Optional[str] = None,
    run_time_bjt: Optional[str] = None,
) -> Tuple[str, str]:
    """Build a compact real-time alert for newly detected Priority 1-2 events.

    Args:
        new_items: Newly discovered high-priority NewsItem objects.
        movers: Watchlist QuoteMover objects.
        ai_summary: Optional LLM-generated Chinese overview.
        run_time_bjt: Optional timestamp string in Beijing Time.

    Returns:
        Tuple of (title, markdown_body).
    """
    ts = run_time_bjt or format_bjt_time()
    title = f"美股突发催化提醒 ({ts} BJT)"
    sections: List[str] = [f"### {title}\n"]

    if ai_summary:
        sections.append(f"**AI 核心研判**\n{ai_summary}\n")

    if movers:
        mover_lines = ["**异动行情**"]
        for m in movers:
            sign = "+" if m.change_pct >= 0 else ""
            mover_lines.append(
                f"- **{m.ticker}**: ${m.price:.2f} ({sign}{m.change_pct:.2f}%, {m.session})"
            )
        sections.append("\n".join(mover_lines) + "\n")

    if new_items:
        lines = ["**最新重磅消息**"]
        lines.extend(_format_item_line(i) for i in new_items[:12])
        sections.append("\n".join(lines))

    sections.append("\n" + FRESHNESS_LEGEND)

    return title, "\n".join(sections).strip()
