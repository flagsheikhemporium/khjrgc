# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Factors calculated from price data: trend, liquidity, volatility, spread and market regime."""

import bisect
import math
from statistics import mean

from .db import db


class PriceSeries:
    """Daily prices of one stock in ascending date order."""

    def __init__(self, ticker: str, rows):
        self.ticker = ticker
        self.dates = [r[0] for r in rows]
        self.o = [r[1] for r in rows]
        self.h = [r[2] for r in rows]
        self.l = [r[3] for r in rows]
        self.c = [r[4] for r in rows]
        self.v = [r[5] or 0.0 for r in rows]

    def __len__(self):
        return len(self.dates)

    def index_on_or_before(self, date: str):
        i = bisect.bisect_right(self.dates, date) - 1
        return i if i >= 0 else None

    def index_after(self, date: str):
        i = bisect.bisect_right(self.dates, date)
        return i if i < len(self.dates) else None


def load_prices(conn, ticker: str, start: str = None, end: str = None) -> PriceSeries:
    sql = "SELECT date, o, h, l, c, v FROM prices_daily WHERE ticker = ?"
    params = [ticker]
    if start:
        sql += " AND date >= ?"
        params.append(start)
    if end:
        sql += " AND date <= ?"
        params.append(end)
    rows = [r for r in conn.execute(sql + " ORDER BY date", params).fetchall()
            if r[4] is not None and r[4] > 0 and r[2] is not None and r[3] is not None and r[3] > 0]
    return PriceSeries(ticker, [tuple(r) for r in rows])


def _ma(values, end_idx, n):
    if end_idx + 1 < n:
        return None
    return mean(values[end_idx + 1 - n:end_idx + 1])


def corwin_schultz(ps: PriceSeries, i: int, n: int = 20):
    """Spread estimate from daily highs and lows (Corwin & Schultz 2012), average of n days."""
    k = 3 - 2 * math.sqrt(2)
    estimates = []
    for j in range(max(1, i - n + 1), i + 1):
        h1, l1, h2, l2 = ps.h[j - 1], ps.l[j - 1], ps.h[j], ps.l[j]
        if min(h1, l1, h2, l2) <= 0:
            continue
        beta = math.log(h1 / l1) ** 2 + math.log(h2 / l2) ** 2
        gamma = math.log(max(h1, h2) / min(l1, l2)) ** 2
        alpha = (math.sqrt(2 * beta) - math.sqrt(beta)) / k - math.sqrt(gamma / k)
        s = 2 * (math.exp(alpha) - 1) / (1 + math.exp(alpha))
        estimates.append(max(0.0, s))
    return min(mean(estimates), 0.10) if estimates else None


def technicals(ps: PriceSeries, i: int) -> dict:
    """Factors after the close of day i (uses only days <= i)."""
    c = ps.c[i]
    lo = max(0, i - 19)
    dollar_vol = [ps.c[j] * ps.v[j] for j in range(lo, i + 1)]
    trs = []
    for j in range(max(1, lo), i + 1):
        trs.append(max(ps.h[j], ps.c[j - 1]) - min(ps.l[j], ps.c[j - 1]))
    rets = [ps.c[j] / ps.c[j - 1] - 1 for j in range(max(1, lo), i + 1) if ps.c[j - 1] > 0]
    hi_start = max(0, i - 251)
    high_52w = max(ps.h[hi_start:i + 1])
    ma20, ma50 = _ma(ps.c, i, 20), _ma(ps.c, i, 50)
    ma20_prev = _ma(ps.c, i - 5, 20) if i >= 5 else None
    return {
        "date": ps.dates[i],
        "close": c,
        "ma20": ma20,
        "ma50": ma50,
        "ma20_rising": (ma20 is not None and ma20_prev is not None and ma20 > ma20_prev),
        "above_ma50": (ma50 is not None and c > ma50),
        "dist_52w_high": c / high_52w if high_52w else None,
        "adv20": mean(dollar_vol) if dollar_vol else 0.0,
        "atr20_pct": (mean(trs) / c) if trs and c else None,
        "max_ret20": max(rets) if rets else 0.0,
        "ret20": (c / ps.c[lo] - 1) if ps.c[lo] else None,
        "spread": corwin_schultz(ps, i),
        "days": i + 1,
    }


# Direction of the penny market (breadth). The limit was fixed in advance and is NOT tuned on backtests.
BREADTH_DAYS = 20          # trading days
BREADTH_RED = -0.10        # 20-day median return of liquid sub-$5 stocks <= -10% -> risk off
BREADTH_MIN_PRICE = 0.05
BREADTH_MAX_PRICE = 5.0
BREADTH_MIN_DOLLAR_VOL = 50_000
BREADTH_MIN_STOCKS = 200


class Regime:
    """Market regime: IWM vs its 50/200-day averages + the penny market's own 20-day direction.

    green = IWM above both averages, red = IWM below both OR
    the median sub-$5 stock has fallen at least 10% in 20 trading days, otherwise neutral.
    """

    def __init__(self, conn):
        self.conn = conn
        self.ps = load_prices(conn, "IWM")
        self.days = [r[0] for r in conn.execute("SELECT day FROM price_days WHERE rows > 0 ORDER BY day")]
        self._breadth = {}

    def breadth(self, date: str):
        """Median return of liquid sub-$5 stocks over the last 20 trading days (only data known at that time)."""
        i = bisect.bisect_right(self.days, date) - 1
        if i < BREADTH_DAYS:
            return None
        d0, d1 = self.days[i - BREADTH_DAYS], self.days[i]
        if d1 in self._breadth:
            return self._breadth[d1]
        rows = self.conn.execute(
            """SELECT a.c, b.c FROM prices_daily a
               JOIN prices_daily b ON b.ticker = a.ticker AND b.date = ?
               WHERE a.date = ? AND a.c >= ? AND a.c < ? AND a.c * a.v >= ?""",
            (d1, d0, BREADTH_MIN_PRICE, BREADTH_MAX_PRICE, BREADTH_MIN_DOLLAR_VOL)).fetchall()
        rets = sorted(r[1] / r[0] - 1 for r in rows if r[0] and r[1])
        val = None
        if len(rets) >= BREADTH_MIN_STOCKS:
            m = len(rets) // 2
            val = rets[m] if len(rets) % 2 else (rets[m - 1] + rets[m]) / 2
        self._breadth[d1] = val
        return val

    def market12(self, date: str):
        """12-month change of the penny market as in study 05: median price change of today's liquid sub-$5
        stocks from 12 months ago (about 252 trading days)."""
        i = bisect.bisect_right(self.days, date) - 1
        if i < 252:
            return None
        d0, d1 = self.days[i - 252], self.days[i]
        key = ("m12", d1)
        if key in self._breadth:
            return self._breadth[key]
        rows = self.conn.execute(
            """SELECT a.c, b.c FROM prices_daily b
               JOIN prices_daily a ON a.ticker = b.ticker AND a.date = ?
               WHERE b.date = ? AND b.c >= ? AND b.c < ? AND b.c * b.v >= ?""",
            (d0, d1, BREADTH_MIN_PRICE, BREADTH_MAX_PRICE, BREADTH_MIN_DOLLAR_VOL * 2)).fetchall()
        rets = sorted(r[1] / r[0] - 1 for r in rows if r[0] and r[1])
        val = None
        if len(rets) >= 100:
            m = len(rets) // 2
            val = rets[m] if len(rets) % 2 else (rets[m - 1] + rets[m]) / 2
        self._breadth[key] = val
        return val

    def iwm(self, date: str) -> str:
        i = self.ps.index_on_or_before(date)
        if i is None or i < 200:
            return "neutral"
        c = self.ps.c[i]
        ma50, ma200 = _ma(self.ps.c, i, 50), _ma(self.ps.c, i, 200)
        if c > ma50 and c > ma200:
            return "green"
        if c < ma50 and c < ma200:
            return "red"
        return "neutral"

    def at(self, date: str) -> str:
        b = self.breadth(date)
        if b is not None and b <= BREADTH_RED:
            return "red"
        return self.iwm(date)


REGIME_LABEL = {"green": "🟢 Risk on", "neutral": "🟡 Neutral", "red": "🔴 Risk off"}


def current_regime() -> str:
    with db() as conn:
        r = Regime(conn)
        return r.at(r.ps.dates[-1]) if len(r.ps) else "neutral"
