"""Benchmark: a typical sub-$5 stock over the same days as the signal.

Why this does not raise false alarms:
  * The benchmark is the MEDIAN of hundreds or thousands of stocks: a single bad price or
    split does not move it.
  * Price changes above 20x or below 1/20 are dropped (an unadjusted split or a data
    error). The number dropped is stored so it can be checked.
  * Common stocks only (no warrants, preferreds or ETFs), the same liquidity floor as the
    Tenbagger Screen (daily dollar volume at least $100,000) and the same price range ($0.05-5).
  * Delisted stocks are included at their last price (no survivorship bias).
  * With fewer than 200 stocks no benchmark is calculated at all (no guessing).
The benchmark is "buy and hold" without costs; signal costs are deducted the same way in the view.
"""

import statistics

from . import config, strategy

MIN_STOCKS = 200
RATIO_MIN, RATIO_MAX = 0.05, 20.0
MIN_DOLLAR_VOL = 100_000


def penny_basket(conn, d1: str, d2: str, cache: dict = None):
    """Median return of sub-$5 stocks d1 -> d2: {"median", "tmean", "n", "dropped"} or None."""
    if not d1 or not d2:
        return None
    key = (d1[:10], d2[:10])
    if cache is not None and key in cache:
        return cache[key]
    rows = conn.execute(
        """
        SELECT p1.c AS c1,
               (SELECT p2.c FROM prices_daily p2 WHERE p2.ticker = p1.ticker AND p2.date <= ? AND p2.date >= ?
                ORDER BY p2.date DESC LIMIT 1) AS c2
        FROM prices_daily p1
        WHERE p1.date = ? AND p1.c >= ? AND p1.c < ? AND p1.c * p1.v >= ?
          AND p1.ticker IN (SELECT ticker FROM securities WHERE is_common = 1)
        """,
        (key[1], key[0], key[0], strategy.MIN_PRICE, config.SCOPE_MAX_PRICE, MIN_DOLLAR_VOL),
    ).fetchall()
    ratios = [r[1] / r[0] for r in rows if r[0] and r[1]]
    good = sorted(x for x in ratios if RATIO_MIN <= x <= RATIO_MAX)
    res = None
    if len(good) >= MIN_STOCKS:
        cut = len(good) // 20
        trimmed = good[cut:len(good) - cut] or good
        res = {"median": statistics.median(good) - 1, "tmean": statistics.fmean(trimmed) - 1,
               "n": len(good), "dropped": len(ratios) - len(good)}
    if cache is not None:
        cache[key] = res
    return res
