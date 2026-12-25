"""CLI entrypoint for US Stock News Radar."""

import argparse
import logging
from pathlib import Path
from typing import List, Optional

from us_stock_news_radar.config import AppSettings, load_config
from us_stock_news_radar.formatter import format_daily_brief, format_realtime_alert
from us_stock_news_radar.notifiers import dispatch_notifications
from us_stock_news_radar.processor import (
    StateStore,
    analyze_items_with_llm,
    classify_and_score,
    filter_recent_items,
)
from us_stock_news_radar.sources import fetch_all_sources, fetch_watchlist_quotes

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("us_stock_news_radar")


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="US Stock News Radar: fetch, score, and push US market catalysts."
    )
    parser.add_argument(
        "--mode",
        choices=["daily", "monitor"],
        required=True,
        help="Run mode: 'daily' for scheduled digest, 'monitor' for new P1-P2 alerts.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config/watchlist.yaml"),
        help="Path to watchlist YAML configuration.",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=Path("state/seen_items.json"),
        help="Path to seen-items JSON state file.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print formatted output to stdout without sending webhooks.",
    )
    return parser.parse_args(argv)


def run_radar(
    mode: str,
    config_path: Path,
    state_path: Path,
    dry_run: bool = False,
) -> int:
    """Execute one radar cycle in either daily or monitor mode.

    Args:
        mode: Either 'daily' or 'monitor'.
        config_path: Path to watchlist YAML config.
        state_path: Path to state JSON file.
        dry_run: If True, print Markdown instead of calling webhooks.

    Returns:
        Process exit code (0 on success).
    """
    settings = AppSettings.from_env()
    config = load_config(config_path)
    state_store = StateStore(state_path)

    watchlist_tickers = [str(t).upper() for t in config.get("watchlist", {}).keys()]
    threshold_pct = float(config.get("premarket_move_threshold_pct", 5.0))

    raw_items = fetch_all_sources(config, settings.sec_user_agent, state_path.parent)
    max_age_hours = float(
        config.get(
            "daily_max_age_hours" if mode == "daily" else "monitor_max_age_hours",
            36.0 if mode == "daily" else 6.0,
        )
    )
    fetched_total = len(raw_items)
    raw_items = filter_recent_items(raw_items, max_age_hours)
    logger.info(
        "Freshness filter (%.0fh): kept %d of %d items.",
        max_age_hours,
        len(raw_items),
        fetched_total,
    )
    scored_items = classify_and_score(raw_items, config)
    movers = fetch_watchlist_quotes(watchlist_tickers, threshold_pct=threshold_pct)

    logger.info(
        "Fetched %d raw items -> %d scored items, %d quote movers.",
        len(raw_items),
        len(scored_items),
        len(movers),
    )

    if mode == "daily":
        ai_summary = analyze_items_with_llm(scored_items, settings, max_items=15)
        title, body = format_daily_brief(scored_items, movers, ai_summary=ai_summary)
        state_store.mark_seen(scored_items)
        state_store.save()
    else:
        unseen_high = [
            item
            for item in scored_items
            if item.priority <= 2 and not state_store.is_seen(item.item_id)
        ]
        if not unseen_high and not movers:
            logger.info("No new high-priority items or movers detected.")
            state_store.save()
            return 0
        ai_summary = analyze_items_with_llm(unseen_high, settings, max_items=10)
        title, body = format_realtime_alert(
            unseen_high, movers, ai_summary=ai_summary
        )
        state_store.mark_seen(unseen_high)
        state_store.save()

    if dry_run:
        print(body)
        return 0

    channels = dispatch_notifications(title, body, settings)
    logger.info("Dispatched '%s' to channels: %s", title, channels or ["none"])
    return 0


def main() -> None:
    """CLI entrypoint."""
    args = parse_args()
    raise SystemExit(
        run_radar(
            mode=args.mode,
            config_path=args.config,
            state_path=args.state,
            dry_run=args.dry_run,
        )
    )


if __name__ == "__main__":
    main()
