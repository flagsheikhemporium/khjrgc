"""Company descriptions: free ticker details from Massive (formerly Polygon.io).

Description, website, employees and listing date. The free tier allows 5 calls a minute, so they are
fetched only for the most important companies (signals, screened companies, the watchlist) and the data is
refreshed every 60 days.
"""

import time

from .. import config
from ..db import db
from ..fetch import FetchError, get_json

DETAILS_URL = "https://api.massive.com/v3/reference/tickers/{ticker}"
REFRESH_DAYS = 60


def _targets(conn) -> list:
    """[(cik, ticker)] in order of importance: signals, watchlist, screen, clean insider buyers."""
    stale_before = int(time.time()) - REFRESH_DAYS * 86400
    rows = conn.execute(
        """
        SELECT cik, ticker, MIN(prio) AS prio FROM (
            -- First: companies under $5 with cash flow figures but no share count in SEC data
            -- (A/B share classes). Without a share count, market cap and P/B cannot be calculated.
            SELECT s.cik, s.ticker, -1 AS prio FROM securities s
            WHERE s.active = 1 AND s.is_common = 1 AND s.cik IS NOT NULL AND s.last_close < ?
              AND s.cik IN (SELECT cik FROM facts WHERE concept = 'op_cf')
              AND s.cik NOT IN (SELECT cik FROM facts WHERE concept IN ('shares_dei', 'shares_bs', 'shares_wavg'))
            UNION ALL SELECT cik, ticker, 0 AS prio FROM signals
            UNION ALL SELECT w.cik, m.ticker, 1 FROM watchlist w JOIN company_metrics m ON m.cik = w.cik
            UNION ALL SELECT cik, ticker, 2 FROM track_screen WHERE passed = 1
            UNION ALL SELECT cik, ticker, 3 FROM track_screen
        )
        WHERE ticker IS NOT NULL
          AND (cik NOT IN (SELECT cik FROM company_profile WHERE fetched >= ?)
               OR (prio = -1 AND cik IN (SELECT cik FROM company_profile WHERE shares IS NULL AND fetched < ?)))
        GROUP BY cik
        ORDER BY prio, cik
        """,
        (config.SCOPE_MAX_PRICE, stale_before, int(time.time()) - 7 * 86400),
    ).fetchall()
    return [(r["cik"], r["ticker"]) for r in rows]


def collect(limit: int = 30):
    if not config.MASSIVE_API_KEY:
        raise FetchError("PENNYSTOCK_MASSIVE_API_KEY is missing")
    with db() as conn:
        todo = _targets(conn)[:limit]
    done = found = 0
    for cik, ticker in todo:
        data = get_json(DETAILS_URL.format(ticker=ticker),
                        headers={"Authorization": f"Bearer {config.MASSIVE_API_KEY}"})
        r = (data or {}).get("results") or {}
        homepage = (r.get("homepage_url") or "").strip()
        if homepage and not homepage.startswith(("http://", "https://")):
            homepage = "https://" + homepage
        with db() as conn:
            conn.execute(
                "INSERT INTO company_profile (cik, ticker, description, homepage, employees, list_date, sic_desc, "
                "fetched, status, shares, shares_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(cik) DO UPDATE SET ticker = excluded.ticker, description = excluded.description, "
                "homepage = excluded.homepage, employees = excluded.employees, list_date = excluded.list_date, "
                "sic_desc = excluded.sic_desc, fetched = excluded.fetched, status = excluded.status, "
                "shares = excluded.shares, shares_date = excluded.shares_date",
                (cik, ticker, (r.get("description") or "")[:4000] or None, homepage or None,
                 r.get("total_employees"), r.get("list_date"), r.get("sic_description"), int(time.time()),
                 "ok" if r else "not_found",
                 # Total of all share classes (Massive), a fallback for companies with A/B classes
                 r.get("weighted_shares_outstanding") or r.get("share_class_shares_outstanding"),
                 time.strftime("%Y-%m-%d")),
            )
        done += 1
        found += 1 if r.get("description") else 0
    return done, f"{done} company profiles updated, {found} with a description"
