"""Unit tests for RSS and SEC 8-K Atom parsing."""

from us_stock_news_radar.sources import parse_rss_items, parse_sec_8k_atom


SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>FinancialJuice</title>
    <item>
      <title>Fed signals slower pace of rate cuts in 2027</title>
      <link>https://www.financialjuice.com/news/123</link>
      <pubDate>Mon, 21 Dec 2026 09:00:00 GMT</pubDate>
      <description>&lt;p&gt;Macro update from FOMC.&lt;/p&gt;</description>
    </item>
  </channel>
</rss>
"""

SAMPLE_SEC_ATOM = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>8-K - Red Cat Holdings, Inc. (0000748268) (Filer)</title>
    <link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/748268/0001.htm"/>
    <summary type="html">Item 1.01 Entry into a Material Definitive Agreement</summary>
    <updated>2026-12-21T08:30:00-05:00</updated>
  </entry>
</feed>
"""


def test_parse_rss_items() -> None:
    """Standard RSS 2.0 items should parse cleanly with stripped HTML."""
    items = parse_rss_items(SAMPLE_RSS, "FinancialJuice", default_category="macro")
    assert len(items) == 1
    assert items[0].title == "Fed signals slower pace of rate cuts in 2027"
    assert items[0].url == "https://www.financialjuice.com/news/123"
    assert items[0].summary == "Macro update from FOMC."
    assert items[0].published_at.startswith("2026-12-21T09:00:00")


def test_parse_sec_8k_atom_with_cik_mapping() -> None:
    """SEC 8-K Atom entries should map 10-digit CIK to ticker symbol."""
    cik_map = {"0000748268": "RCAT"}
    items = parse_sec_8k_atom(SAMPLE_SEC_ATOM, cik_map)
    assert len(items) == 1
    assert items[0].matched_tickers == ["RCAT"]
    assert items[0].title.startswith("[RCAT]")
    assert items[0].category == "sec_8k"
    assert items[0].published_at.startswith("2026-12-21T13:30:00")
