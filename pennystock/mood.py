"""Fear & greed index for the whole US stock market from the app's own data (no paid sources).

Seven gauges following the idea of CNN's Fear & Greed index. Each gauge is turned into a score of 0-100
by comparing today's value with its own history (percentile within the last 500 trading days,
past data only, no look-ahead). The index is the average of the gauge scores.

  0-24 extreme fear · 25-44 fear · 45-55 neutral · 56-75 greed · 76-100 extreme greed

EXTRA INFORMATION: does not affect signals and is not sent as notifications. 25-year test: docs/RESEARCH.md, study 18.
"""

import bisect
import datetime as dt
import json
import math
from collections import deque

from .db import db
from .factors import Regime, load_prices

WINDOW = 500          # history used for scoring (trading days)
MIN_HISTORY = 60      # at least this many earlier values before a gauge is scored
MIN_PARTS = 4         # the index is calculated when at least this many gauges are available
UNIVERSE_MIN_PRICE = 1.0
UNIVERSE_MIN_DOLLAR_VOL = 250_000

LEVELS = [(25, "extreme_fear", "Extreme fear"), (45, "fear", "Fear"), (56, "neutral", "Neutral"),
          (76, "greed", "Greed"), (101, "extreme_greed", "Extreme greed")]

# key, name, inverted (True = a large raw value means fear), glossary anchor, explanation
PARTS = [
    ("momentum", "Market trend", False, "fg-trend",
     "S&P 500 (SPY) relative to its 125-day average. Price clearly above the average = greed."),
    ("strength", "New highs vs. lows", False, "fg-highs",
     "How many stocks made a 52-week high compared with a 52-week low (10-day sum)."),
    ("breadth", "Breadth of the rise", False, "fg-breadth",
     "Dollar volume of rising stocks relative to falling ones, 10 days. A broad rise = greed."),
    ("volatility", "Volatility", True, "fg-volatility",
     "20-day volatility of the S&P 500 relative to its one-year level. High volatility = fear. Replaces the VIX index."),
    ("junk", "Junk bond demand", False, "fg-junk",
     "High-yield bonds (HYG) vs. Treasuries (IEF), 20-day return gap. When investors buy risk, they are greedy."),
    ("safe_haven", "Flight to safety", False, "fg-haven",
     "Stocks (SPY) vs. long Treasuries (TLT), 20-day return gap. When money flees to bonds, there is fear."),
    ("insiders", "Insider buying", True, "fg-insiders",
     "Number of open-market insider buys in 30 days. Management buys its own shares when fear has pushed prices down."),
]


# Study 18 (QuantConnect 2000-2025, run 2026-12-03): average return over the next 12 months by index
# level. Criteria were set before the run: extreme fear had to beat extreme greed in ALL periods.
# Result: did NOT pass (won only in 2010-2019, narrowly). The index is a mood gauge with no tested buying edge.
TEST = {
    "passed": False,
    "levels": ["Extreme fear", "Fear", "Neutral", "Greed", "Extreme greed"],
    "rows": [
        ("S&P 500 (SPY)", "2000–2009", [0.6, -1.2, -0.4, 1.9, 9.2]),
        ("S&P 500 (SPY)", "2010–2019", [14.7, 13.2, 13.0, 12.9, 14.2]),
        ("S&P 500 (SPY)", "2020–2025", [12.6, 7.7, 16.8, 22.1, 25.2]),
        ("Small caps (IWM)", "2000–2009", [7.2, 4.6, 5.1, 6.3, 14.3]),
        ("Small caps (IWM)", "2010–2019", [11.4, 10.9, 11.0, 10.2, 12.3]),
        ("Small caps (IWM)", "2020–2025", [15.1, 2.0, 11.5, 15.2, 21.1]),
    ],
    "share": {"extreme_fear": 18, "extreme_greed": 13, "median": 52},
}


def level(value):
    """(key, display name) for a value of 0-100."""
    if value is None:
        return ("none", "No data")
    for lim, key, label in LEVELS:
        if value < lim:
            return (key, label)
    return LEVELS[-1][1:]


def percentile(history: list, value: float) -> float:
    """Percentile (0-100) of a value within its history. Ties count as half."""
    below = sum(1 for h in history if h < value)
    equal = sum(1 for h in history if h == value)
    return 100.0 * (below + 0.5 * equal) / len(history)


def score_series(dates: list, raw: dict, inverted: bool) -> dict:
    """Daily scores: today's value compared with at most WINDOW earlier values (no look-ahead)."""
    out, hist = {}, deque(maxlen=WINDOW)
    for d in dates:
        v = raw.get(d)
        if v is None:
            continue
        if len(hist) >= MIN_HISTORY:
            p = percentile(list(hist) + [v], v)
            out[d] = round(100 - p if inverted else p, 1)
        hist.append(v)
    return out


def combine(parts: dict) -> float:
    vals = [v for v in parts.values() if v is not None]
    return round(sum(vals) / len(vals), 1) if len(vals) >= MIN_PARTS else None


# ---------- raw values ----------

def _ret(ps, i, n):
    return ps.c[i] / ps.c[i - n] - 1 if i >= n and ps.c[i - n] else None


def _etf_parts(conn) -> dict:
    """momentum, volatility, junk and safe_haven from ETF prices."""
    spy, hyg, ief, tlt = (load_prices(conn, t) for t in ("SPY", "HYG", "IEF", "TLT"))
    out = {"momentum": {}, "volatility": {}, "junk": {}, "safe_haven": {}}
    rets = [None] + [math.log(spy.c[i] / spy.c[i - 1]) for i in range(1, len(spy))]
    for i, d in enumerate(spy.dates):
        if i >= 124:
            ma = sum(spy.c[i - 124:i + 1]) / 125
            out["momentum"][d] = spy.c[i] / ma - 1
        if i >= 250:
            r20, r250 = rets[i - 19:i + 1], rets[i - 249:i + 1]
            s20, s250 = _std(r20), _std(r250)
            if s250:
                out["volatility"][d] = s20 / s250
        r_spy = _ret(spy, i, 20)
        j = tlt.index_on_or_before(d)
        if r_spy is not None and j is not None and tlt.dates[j] == d:
            r_tlt = _ret(tlt, j, 20)
            if r_tlt is not None:
                out["safe_haven"][d] = r_spy - r_tlt
    for i, d in enumerate(hyg.dates):
        j = ief.index_on_or_before(d)
        if j is None or ief.dates[j] != d:
            continue
        a, b = _ret(hyg, i, 20), _ret(ief, j, 20)
        if a is not None and b is not None:
            out["junk"][d] = a - b
    return out, spy.dates


def _std(xs):
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else None


def _market_parts(conn) -> dict:
    """strength and breadth from all common stocks. Goes through prices one stock at a time
    (ordered by ticker, date), so little memory is used: 52-week highs with a sliding window."""
    per_day = {}   # day -> [highs, lows, rising volume, falling volume]
    cur = conn.execute(
        """SELECT p.ticker, p.date, p.c, p.v FROM prices_daily p
           WHERE p.c > 0 AND p.ticker IN (SELECT ticker FROM securities WHERE is_common = 1)
           ORDER BY p.ticker, p.date""")
    span = 251   # the previous 251 trading days = 52 weeks
    last_t, k, prev_c, mx, mn = None, 0, None, deque(), deque()
    for t, d, c, v in cur:
        if t != last_t:
            last_t, k, prev_c, mx, mn = t, 0, None, deque(), deque()
        # Sliding maximum and minimum of the previous days (indexes k-251 ... k-1), linear time
        while mx and mx[0][0] < k - span:
            mx.popleft()
        while mn and mn[0][0] < k - span:
            mn.popleft()
        v = v or 0.0
        if c >= UNIVERSE_MIN_PRICE and c * v >= UNIVERSE_MIN_DOLLAR_VOL:
            row = per_day.setdefault(d, [0, 0, 0.0, 0.0])
            if k >= span:
                if c > mx[0][1]:
                    row[0] += 1
                elif c < mn[0][1]:
                    row[1] += 1
            if prev_c:
                if c > prev_c:
                    row[2] += c * v
                elif c < prev_c:
                    row[3] += c * v
        while mx and mx[-1][1] <= c:
            mx.pop()
        mx.append((k, c))
        while mn and mn[-1][1] >= c:
            mn.pop()
        mn.append((k, c))
        prev_c = c
        k += 1
    days = sorted(per_day)
    strength, breadth = {}, {}
    for k in range(9, len(days)):
        win = [per_day[days[x]] for x in range(k - 9, k + 1)]
        h, l = sum(r[0] for r in win), sum(r[1] for r in win)
        up, dn = sum(r[2] for r in win), sum(r[3] for r in win)
        if h + l >= 20:
            strength[days[k]] = (h - l) / (h + l)
        if up + dn > 0:
            breadth[days[k]] = up / (up + dn)
    return {"strength": strength, "breadth": breadth}


def _insider_part(conn, dates: list) -> dict:
    """Open-market insider buys (code P), number of different companies in a 30-day window. The window ends 3 days
    before the calculation day, because Form 4 is filed within two trading days (the newest would be missing)."""
    rows = conn.execute("SELECT tx_date, issuer_cik FROM insider_trades WHERE tx_code = 'P' AND tx_date IS NOT NULL "
                        "ORDER BY tx_date").fetchall()
    if not rows:
        return {}
    tx_dates = [r[0] for r in rows]
    first = tx_dates[0]
    out = {}
    for d in dates:
        end = (dt.date.fromisoformat(d) - dt.timedelta(days=3)).isoformat()
        start = (dt.date.fromisoformat(d) - dt.timedelta(days=33)).isoformat()
        if start < first:
            continue
        a, b = bisect.bisect_right(tx_dates, start), bisect.bisect_right(tx_dates, end)
        out[d] = float(len({rows[x][1] for x in range(a, b)}))
    return out


# ---------- calculation and storage ----------

def compute():
    """Recalculates the whole history (about half a minute) and stores it in mood_daily."""
    with db() as conn:
        etf, dates = _etf_parts(conn)
        raw = dict(etf)
        raw.update(_market_parts(conn))
        raw["insiders"] = _insider_part(conn, dates)
        scores = {key: score_series(dates, raw.get(key, {}), inv) for key, _n, inv, _a, _e in PARTS}
        rows = []
        for d in dates:
            parts = {key: scores[key].get(d) for key, *_ in PARTS}
            value = combine(parts)
            if value is None:
                continue
            comps = {key: {"score": parts[key], "raw": (round(raw[key][d], 6) if d in raw.get(key, {}) else None)}
                     for key, *_ in PARTS}
            rows.append((d, value, level(value)[0], json.dumps(comps)))
        if not rows:
            return 0, "not enough history (about one year of prices is needed)"
        conn.execute("BEGIN")
        conn.execute("DELETE FROM mood_daily")
        conn.executemany("INSERT INTO mood_daily (date, value, level, comps) VALUES (?, ?, ?, ?)", rows)
        conn.execute("COMMIT")
    last = rows[-1]
    return len(rows), f"fear & greed {last[1]:.0f} ({level(last[1])[1]}) {last[0]}, history {len(rows)} days"


def latest(conn=None) -> dict:
    """For the sidebar: latest value. A light query on every page."""
    def q(c):
        r = c.execute("SELECT date, value FROM mood_daily ORDER BY date DESC LIMIT 1").fetchone()
        if not r:
            return None
        key, label = level(r[1])
        return {"date": r[0], "value": round(r[1]), "key": key, "label": label}
    if conn is not None:
        return q(conn)
    with db() as c:
        return q(c)


def page() -> dict:
    """Data of the Fear & greed page: now, yesterday, a week and a month ago, gauges, history and crash state."""
    with db() as conn:
        rows = [dict(r) for r in conn.execute("SELECT date, value, level, comps FROM mood_daily ORDER BY date")]
        if not rows:
            return None
        now = rows[-1]

        def ago(n):
            i = len(rows) - 1 - n
            return rows[i] if i >= 0 else None
        history = []
        for label, r in (("Now", now), ("Yesterday", ago(1)), ("A week ago", ago(5)), ("A month ago", ago(21))):
            if r:
                history.append({"label": label, "date": r["date"], "value": round(r["value"]),
                                 "key": level(r["value"])[0], "name": level(r["value"])[1]})
        comps = json.loads(now["comps"])
        parts = []
        for key, name, inv, anchor, expl in PARTS:
            c = comps.get(key) or {}
            s = c.get("score")
            parts.append({"key": key, "name": name, "anchor": anchor, "expl": expl, "score": s,
                          "raw": c.get("raw"), "level": level(s)[0], "label": level(s)[1] if s is not None else "No data"})
        market_last = conn.execute("SELECT MAX(day) FROM price_days WHERE rows > 0").fetchone()[0]
        mkt12 = Regime(conn).market12(market_last) if market_last else None
        passed = conn.execute("SELECT COUNT(*) FROM track_screen WHERE track = 'X' AND passed = 1").fetchone()[0]
    from .tracks import MKT_CRASH_12M
    series = [(r["date"], r["value"]) for r in rows[-260:]]
    key, label = level(now["value"])
    return {"date": now["date"], "value": round(now["value"]), "key": key, "label": label,
            "angle": gauge_angle(now["value"]), "history": history, "parts": parts,
            "chart": chart_points(series), "n_days": len(rows),
            "mkt12": mkt12, "crash": mkt12 is not None and mkt12 <= MKT_CRASH_12M, "crash_limit": MKT_CRASH_12M,
            "passed": passed}


def gauge_angle(value: float) -> dict:
    """Tip of the meter needle (radius 105) and value dot on the arc (radius 120) in SVG coordinates,
    centre 150,150: 0 = left, 100 = right."""
    a = math.pi * (1 - max(0.0, min(100.0, value)) / 100)
    return {"x": round(150 + 105 * math.cos(a), 1), "y": round(150 - 105 * math.sin(a), 1),
            "bx": round(150 + 120 * math.cos(a), 1), "by": round(150 - 120 * math.sin(a), 1)}


def chart_points(series: list, w: int = 1000, h: int = 220) -> dict:
    """History curve as SVG (polyline), values 0-100 vertically, starts of months on the x axis."""
    if len(series) < 2:
        return {"points": "", "ticks": [], "w": w, "h": h}
    n = len(series)
    pts = " ".join(f"{round(i * w / (n - 1), 1)},{round(h - v / 100 * h, 1)}" for i, (_d, v) in enumerate(series))
    ticks, last_m = [], None
    for i, (d, _v) in enumerate(series):
        if d[:7] != last_m:
            last_m = d[:7]
            ticks.append({"x": round(i * w / (n - 1), 1), "label": f"{int(d[5:7])}/{d[2:4]}"})
    return {"points": pts, "ticks": ticks[1:], "w": w, "h": h}
