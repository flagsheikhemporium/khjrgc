"""Daily data quality report to the system channel.

After the morning run, checks that price data is fresh and intact and whether today's signals show signs of
data errors (an unadjusted split, an impossible jump or impossible figures).
Does not change signals: the report tells which ones to check before buying.
"""

import datetime as dt
import json
import statistics

from . import config, notify
from .db import db

JUMP = 5.0          # a daily change of at least 5x or at most 1/5 = probable split or data error
MIN_ROWS_SHARE = 0.70


def _jumps(conn, d_prev: str, d_last: str) -> list:
    rows = conn.execute(
        """
        SELECT a.ticker, a.c AS c1, b.c AS c2 FROM prices_daily a
        JOIN prices_daily b ON b.ticker = a.ticker AND b.date = ?
        WHERE a.date = ? AND a.c > 0 AND b.c > 0 AND a.c * a.v >= 10000
          AND (a.c < ? OR b.c < ?)
          AND a.ticker IN (SELECT ticker FROM securities WHERE is_common = 1)
        """, (d_last, d_prev, config.SCOPE_MAX_PRICE, config.SCOPE_MAX_PRICE)).fetchall()
    out = []
    for t, c1, c2 in rows:
        r = c2 / c1
        if r >= JUMP or r <= 1 / JUMP:
            out.append((t, r))
    return sorted(out, key=lambda x: -max(x[1], 1 / x[1]))


def _bad_ohlc(conn, d_last: str) -> int:
    return conn.execute(
        """
        SELECT COUNT(*) FROM prices_daily
        WHERE date = ? AND c > 0 AND c < ? AND (
              l <= 0 OR h < MAX(o, c) * 0.999 OR l > MIN(o, c) * 1.001 OR h > c * 10)
        """, (d_last, config.SCOPE_MAX_PRICE)).fetchone()[0]


def _series_jumps(conn, ticker: str, since: str) -> int:
    cs = [r[0] for r in conn.execute(
        "SELECT c FROM prices_daily WHERE ticker = ? AND date >= ? AND c > 0 ORDER BY date", (ticker, since))]
    return sum(1 for a, b in zip(cs, cs[1:]) if b / a >= JUMP or b / a <= 1 / JUMP)


def check(today: dt.date = None) -> dict:
    today = today or dt.date.today()
    issues = []   # (mark, title, text)
    with db() as conn:
        days = [r for r in conn.execute("SELECT day, rows FROM price_days WHERE rows > 0 ORDER BY day DESC LIMIT 21")]
        if len(days) < 2:
            return {"issues": [("🔴", "No price data", "Fewer than two price days.")], "level": "red"}
        d_last, rows_last = days[0][0], days[0][1]
        d_prev = days[1][0]
        age = (today - dt.date.fromisoformat(d_last)).days
        if age > 4:
            issues.append(("🔴", f"Price data is old ({d_last}, {age} days)",
                           "Fetching prices has failed. Signals and tracking are based on old data."))
        med_rows = statistics.median(r[1] for r in days[1:]) if len(days) > 2 else rows_last
        if med_rows and rows_last < MIN_ROWS_SHARE * med_rows:
            issues.append(("🔴", f"Few price rows ({rows_last}, usually {med_rows:.0f})",
                           "The day's data may be incomplete. Check the collection report."))
        jumps = _jumps(conn, d_prev, d_last)
        screen = {r[0]: r[1] for r in conn.execute(
            "SELECT ticker, data FROM track_screen WHERE track = 'X'")} if _has_table(conn, "track_screen") else {}
        hot = [t for t, _r in jumps if t in screen]
        if jumps:
            sample = ", ".join(f"{t} {r:.1f}x" for t, r in jumps[:12])
            issues.append(("🔴" if hot else "🟡", f"{len(jumps)} sub-$5 stocks moved at least 5-fold in a day",
                           f"Probably a split not yet adjusted, or a data error: {sample}"
                           + (f". On the Tenbagger Screen list: {', '.join(hot[:10])}" if hot else "")))
        bad = _bad_ohlc(conn, d_last)
        if bad:
            issues.append(("🟡", f"{bad} rows where the daily high/low does not add up",
                           "The chart cleans these up, but figures of individual stocks may be wrong."))
        # Today's new signals: jumps within 60 days or impossible figures?
        since = (today - dt.timedelta(days=60)).isoformat()
        flagged = []
        for sid, ticker, snap in conn.execute(
                "SELECT id, ticker, snapshot FROM signals WHERE track = 'X' AND signal_date >= ?",
                ((today - dt.timedelta(days=1)).isoformat(),)):
            m = (json.loads(snap) or {}).get("metrics") or {}
            why = []
            n = _series_jumps(conn, ticker, since)
            if n:
                why.append(f"{n} price jumps in 60 days")
            fcf, mcap, pb = m.get("fcf_ttm"), m.get("market_cap"), m.get("pb")
            if fcf and mcap and fcf / mcap > 0.8:
                why.append(f"FCF yield {fcf / mcap * 100:.0f}%")
            if pb is not None and pb < 0.15:
                why.append(f"P/B {pb:.2f}")
            if why:
                flagged.append(f"{ticker} ({', '.join(why)})")
        if flagged:
            issues.append(("🟡", f"Check before buying: {len(flagged)} new signals",
                           "The figures may be caused by a data error: " + "; ".join(flagged[:10])))
    level = "red" if any(i[0] == "🔴" for i in issues) else "yellow" if issues else "green"
    return {"issues": issues, "level": level, "day": d_last}


def _has_table(conn, name: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone())


def report() -> tuple:
    res = check()
    color = {"red": notify.RED, "yellow": notify.YELLOW, "green": notify.GREEN}[res["level"]]
    if res["issues"]:
        fields = [{"name": f"{m} {t}"[:256], "value": (x or "–")[:1024], "inline": False} for m, t, x in res["issues"][:10]]
        desc = "The checks found something. The signal logic is not changed; these tell you what to check."
    else:
        fields = []
        desc = "✅ Price data is fresh and intact, no signs of data errors in today's signals."
    notify.safe_send("system", embeds=[{
        "title": f"🧪 Data quality report · {res.get('day', '–')}",
        "description": desc, "color": color, "fields": fields,
        "footer": {"text": f"Limits: daily change ≥ {JUMP:g}x, price rows ≥ {MIN_ROWS_SHARE * 100:.0f}% of usual"},
    }])
    return len(res["issues"]), f"quality {res['level']}, findings {len(res['issues'])}"
