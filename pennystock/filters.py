# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Filtering, sorting, search and the watchlist for list pages.

Every parameter is checked against a list of allowed values. User input is never
concatenated into SQL, only predefined columns.
"""

import json
import time
from urllib.parse import urlencode

from . import config
from .db import db

BANDS = {"all": "All prices", "u1": "Under $1", "1to5": "$1–5"}


def pick(value, allowed, default):
    return value if value in allowed else default


def qs(params: dict, **changes) -> str:
    """Builds a query string from the current parameters and changes (None or empty removes)."""
    merged = {k: v for k, v in {**params, **changes}.items() if v not in (None, "", False, 0, "0")}
    return "?" + urlencode(merged) if merged else "?"


def in_band(price, band: str) -> bool:
    if band == "u1":
        return price is not None and price < 1
    if band == "1to5":
        return price is not None and 1 <= price < config.SCOPE_MAX_PRICE
    return True


def sort_rows(rows: list, key_fn, direction: str) -> list:
    """Sorts and always puts missing values last."""
    have = [r for r in rows if key_fn(r) is not None]
    missing = [r for r in rows if key_fn(r) is None]
    have.sort(key=key_fn, reverse=(direction == "desc"))
    return have + missing


# ---------- Insider buys ----------

INSIDER_SORTS = {
    "date": (lambda b: b["tx_date"], lambda c: c["latest"]),
    "value": (lambda b: b["value"], lambda c: c["value"]),
    "change": (lambda b: b["change_pct"], lambda c: c["change_pct"]),
    "price": (lambda b: b["last_close"], lambda c: c["last_close"]),
    "buyers": (lambda b: b["buyers"], lambda c: c["buyers"]),
    "ticker": (lambda b: b["ticker"], lambda c: c["ticker"]),
}
MIN_VALUES = {"0": 0, "10k": 10_000, "50k": 50_000, "100k": 100_000, "500k": 500_000}


def insiders(days: int, band: str, cluster: bool, senior: bool, clean: bool, minval: str,
             sort: str, direction: str) -> dict:
    from . import queries
    from .strategy import SENIOR
    buys = queries.insider_buys(days=days, limit=50000)
    with db() as conn:
        red = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT cik, red_flags, yellow_flags FROM company_metrics")}
    limit = MIN_VALUES.get(minval, 0)
    out = []
    for b in buys:
        if not in_band(b["last_close"], band):
            continue
        if cluster and not b["cluster"]:
            continue
        if senior and not (b["is_officer"] and SENIOR.search(b["officer_title"] or "")):
            continue
        if clean and red.get(b["issuer_cik"], (None, None))[0] != 0:
            continue
        if b["value"] < limit:
            continue
        out.append(b)
    companies = queries.companies_with_buys(out)
    for c in companies:
        c["red_flags"], c["yellow_flags"] = red.get(c["cik"], (None, None))
    buy_key, company_key = INSIDER_SORTS[sort]
    return {
        "buys": sort_rows(out, buy_key, direction),
        "companies": sort_rows(companies, company_key, direction) if sort != "date"
        else sorted(companies, key=lambda c: (c["cluster"], c["latest"], c["value"]), reverse=True),
        "value_total": sum(b["value"] for b in out),
        "cluster_total": sum(1 for c in companies if c["cluster"]),
    }


# ---------- Companies and risks ----------

COMPANY_SORTS = {
    "clean": None,
    "ticker": "m.ticker",
    "price": "m.last_close",
    "mcap": "m.market_cap",
    "dilution": "m.dilution_pct",
    "runway": "m.runway_months",
    "cash": "m.cash",
    "revenue": "m.revenue_ttm",
    "fscore": "m.fscore",
    "flags": "(m.red_flags * 10 + m.yellow_flags)",
    "insider": "ib.val",
}
COMPANY_VIEWS = {"all": "All", "clean": "No red flags", "red": "Red flag"}


def companies(view: str, band: str, q: str, insider: bool, flag: str, sort: str, direction: str,
              page: int, per_page: int = 100) -> dict:
    from . import metrics, queries
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 90 * 86400))
    joins = ("LEFT JOIN (SELECT issuer_cik, COUNT(*) AS n, SUM(shares * price) AS val, MAX(tx_date) AS last "
             "FROM insider_trades WHERE tx_code = 'P' AND price > 0 AND shares > 0 AND filed >= ? AND price < 1000 AND shares * price < 50000000 "
             "GROUP BY issuer_cik) ib ON ib.issuer_cik = m.cik")
    where = ["m.active = 1", "m.last_close IS NOT NULL", "m.last_close < ?"]
    args = [since, config.SCOPE_MAX_PRICE]
    if band == "u1":
        where.append("m.last_close < 1")
    elif band == "1to5":
        where.append("m.last_close >= 1")
    q = (q or "").strip()[:40]
    if q:
        where.append("(m.ticker LIKE ? OR m.name LIKE ?)")
        args += [q.upper() + "%", "%" + q + "%"]
    if insider:
        where.append("ib.n > 0")
    if flag in metrics.FLAG_INFO:
        where.append("m.flags LIKE ?")
        args.append(f'%"flag": "{flag}"%')
    view_sql = {"all": "", "clean": " AND m.red_flags = 0", "red": " AND m.red_flags > 0"}
    base_where = " AND ".join(where)
    col = COMPANY_SORTS[sort]
    if col is None:
        order = "m.red_flags ASC, m.yellow_flags ASC, ib.val DESC NULLS LAST, m.market_cap DESC NULLS LAST"
    else:
        order = f"{col} {'DESC' if direction == 'desc' else 'ASC'} NULLS LAST, m.ticker"
    with db() as conn:
        counts = {}
        for key, extra in view_sql.items():
            counts[key] = conn.execute(f"SELECT COUNT(*) FROM company_metrics m {joins} WHERE {base_where}{extra}",
                                       args).fetchone()[0]
        total = counts[view]
        rows = conn.execute(
            f"SELECT m.*, ib.n AS ib_n, ib.val AS ib_val, ib.last AS ib_last FROM company_metrics m {joins} "
            f"WHERE {base_where}{view_sql[view]} ORDER BY {order} LIMIT ? OFFSET ?",
            args + [per_page, (page - 1) * per_page],
        ).fetchall()
    return {
        "rows": [queries._decorate(dict(r)) for r in rows],
        "total": total,
        "pages": max(1, (total + per_page - 1) // per_page),
        "counts": counts,
    }


# ---------- Signals ----------

SIGNAL_SORTS = {
    "date": lambda s: (s["signal_date"], s["id"]),
    "score": lambda s: s["score"],
    "ret": lambda s: s["ret_net"],
    "ticker": lambda s: s["ticker"],
    "pb": lambda s: (s.get("w") or {}).get("pb"),
    "fcf": lambda s: (s.get("w") or {}).get("fcf_yield"),
    "short": lambda s: (s.get("short") or {}).get("pct"),
}
# ---------- Screen today: passing and near misses ----------

GEM_VIEWS = {"passed": "Passed the screen", "signal": "Signals", "all": "All"}
GEM_SORTS = {
    "score": lambda r: r["score"],
    "ratio": lambda r: r["ratio"],
    "fcf": lambda r: (r["fcf"] / r["market_cap"]) if r.get("fcf") is not None and r.get("market_cap") else None,
    "price": lambda r: r["price"],
    "mcap": lambda r: r["market_cap"],
    "fscore": lambda r: r["fscore"],
    "dilution": lambda r: r["dilution"],
    "event": lambda r: r["event_date"],
    "ticker": lambda r: r["ticker"],
}


def gems(track: str, view: str, band: str, sort: str, direction: str) -> dict:
    with db() as conn:
        raw = [dict(r) for r in conn.execute("SELECT * FROM track_screen WHERE track = ?", (track,))]
    rows = []
    for r in raw:
        snap = json.loads(r["data"])
        m = snap.get("metrics") or {}
        r.update(snap=snap, fscore=m.get("fscore"), fscore_n=m.get("fscore_n"), dilution=m.get("dilution_pct"),
                 ncav=m.get("ncav"), fcf=m.get("fcf_ttm"), pb=m.get("pb"), cash=m.get("cash"), runway=m.get("runway_months"),
                 activists=snap.get("activists") or [],
                 tags=[x["code"] for x in snap.get("reasons", []) if x.get("code")],
                 rejections=snap.get("rejections") or [])
        rows.append(r)
    counts = {"all": len(rows), "passed": sum(1 for r in rows if r["passed"]),
              "signal": sum(1 for r in rows if r["signal"])}
    if view == "passed":
        rows = [r for r in rows if r["passed"]]
    elif view == "signal":
        rows = [r for r in rows if r["signal"]]
    rows = [r for r in rows if in_band(r["price"], band)]
    return {"rows": sort_rows(rows, GEM_SORTS[sort], direction), "counts": counts,
            "as_of": raw[0]["as_of"] if raw else None}


# ---------- Search ----------

def search(q: str) -> list:
    q = (q or "").strip()[:40]
    if not q:
        return []
    with db() as conn:
        rows = conn.execute(
            """
            SELECT cik, ticker, name, last_close, red_flags, yellow_flags, active, 0 AS rnk
            FROM company_metrics WHERE ticker = ?
            UNION ALL
            SELECT s.cik, s.ticker, COALESCE(ci.name, c.name), s.last_close, NULL, NULL, s.active, 1 AS rnk
            FROM securities s LEFT JOIN companies c ON c.cik = s.cik LEFT JOIN company_info ci ON ci.cik = s.cik
            WHERE s.ticker = ? AND s.cik IS NOT NULL
            UNION ALL
            SELECT cik, ticker, name, last_close, red_flags, yellow_flags, active, 2
            FROM company_metrics WHERE ticker LIKE ? OR name LIKE ?
            UNION ALL
            SELECT s.cik, s.ticker, COALESCE(ci.name, c.name), s.last_close, NULL, NULL, s.active, 3
            FROM securities s LEFT JOIN companies c ON c.cik = s.cik LEFT JOIN company_info ci ON ci.cik = s.cik
            WHERE s.cik IS NOT NULL AND s.is_common = 1 AND (s.ticker LIKE ? OR c.name LIKE ?)
            ORDER BY rnk, active DESC, ticker
            LIMIT 80
            """,
            (q.upper(), q.upper(), q.upper() + "%", "%" + q + "%", q.upper() + "%", "%" + q + "%"),
        ).fetchall()
    seen, out = set(), []
    for r in rows:
        if r["cik"] in seen:
            continue
        seen.add(r["cik"])
        out.append(dict(r))
    return out[:40]


# ---------- Watchlist ----------

WATCH_TAGS = {
    "": ("No label", "soon"),
    "interesting": ("Interesting", "run"),
    "wait": ("Wait for a better moment", "warn"),
    "own": ("I own it", "ok"),
    "avoid": ("Decided against", "fail"),
}
WATCH_SORTS = {
    "added": lambda r: r["added"],
    "change": lambda r: r["change_pct"],
    "ticker": lambda r: r["ticker"],
    "score": lambda r: r["score"],
    "price": lambda r: r["last_close"],
}


def watched(cik: int) -> bool:
    with db() as conn:
        return conn.execute("SELECT 1 FROM watchlist WHERE cik = ?", (cik,)).fetchone() is not None


def watched_set() -> set:
    with db() as conn:
        return {r[0] for r in conn.execute("SELECT cik FROM watchlist")}


def _current_price(conn, cik: int):
    row = conn.execute(
        "SELECT last_close, last_close_date FROM securities WHERE cik = ? AND is_common = 1 "
        "AND last_close IS NOT NULL ORDER BY active DESC, length(ticker) LIMIT 1", (cik,)).fetchone()
    if row:
        return row[0], row[1]
    row = conn.execute("SELECT last_close, last_close_date FROM company_metrics WHERE cik = ?", (cik,)).fetchone()
    return (row[0], row[1]) if row else (None, None)


def toggle_watch(cik: int) -> bool:
    """Adds or removes. When adding, the current price is stored so the change can be followed."""
    with db() as conn:
        if conn.execute("SELECT 1 FROM watchlist WHERE cik = ?", (cik,)).fetchone():
            conn.execute("DELETE FROM watchlist WHERE cik = ?", (cik,))
            return False
        price, date = _current_price(conn, cik)
        conn.execute("INSERT INTO watchlist (cik, added, price_added, date_added, tag) VALUES (?, ?, ?, ?, '')",
                     (cik, int(time.time()), price, date))
        return True


def update_watch(cik: int, tag: str, note: str = None) -> None:
    """Label always; note only if it was submitted (None = the old note is kept)."""
    tag = tag if tag in WATCH_TAGS else ""
    with db() as conn:
        if note is None:
            conn.execute("UPDATE watchlist SET tag = ? WHERE cik = ?", (tag, cik))
        else:
            conn.execute("UPDATE watchlist SET tag = ?, note = ? WHERE cik = ?", (tag, note.strip()[:500], cik))


def watchlist(sort: str = "added", direction: str = "desc", tag: str = "") -> dict:
    from . import queries
    with db() as conn:
        rows = [dict(r) for r in conn.execute(
            """
            SELECT w.cik, w.added, w.price_added, w.date_added, w.tag, w.note,
                   m.ticker, m.name, m.market_cap, m.dilution_pct, m.runway_months, m.op_cf_ttm,
                   m.fscore, m.fscore_n, m.red_flags, m.yellow_flags, m.flags,
                   sr.score, sr.passed, sr.signal, NULL AS threshold,
                   (SELECT MAX(tx_date) FROM insider_trades t WHERE t.issuer_cik = w.cik AND t.tx_code = 'P') AS last_buy,
                   (SELECT id FROM signals s WHERE s.cik = w.cik AND s.status IN ('waiting', 'open')
                    ORDER BY s.id DESC LIMIT 1) AS open_signal
            FROM watchlist w
            LEFT JOIN company_metrics m ON m.cik = w.cik
            LEFT JOIN track_screen sr ON sr.cik = w.cik AND sr.track = 'X'
            """)]
        for r in rows:
            r["last_close"], r["last_date"] = _current_price(conn, r["cik"])
            if not r["ticker"]:
                t = conn.execute("SELECT ticker FROM securities WHERE cik = ? ORDER BY active DESC LIMIT 1",
                                 (r["cik"],)).fetchone()
                r["ticker"] = t[0] if t else None
    for r in rows:
        pa, pc = r["price_added"], r["last_close"]
        r["change_pct"] = (pc / pa - 1) * 100 if pa and pc else None
        r["flag_list"] = queries._decorate({"cik": r["cik"], "flags": r["flags"]})["flag_list"] if r["flags"] else []
        r["flags"] = None
        r["tag"] = r["tag"] or ""
    counts = {k: sum(1 for r in rows if r["tag"] == k) for k in WATCH_TAGS}
    if tag in WATCH_TAGS and tag:
        rows = [r for r in rows if r["tag"] == tag]
    rows = sort_rows(rows, WATCH_SORTS.get(sort, WATCH_SORTS["added"]), direction)
    changes = [r["change_pct"] for r in rows if r["change_pct"] is not None]
    return {
        "rows": rows,
        "counts": counts,
        "up": sum(1 for c in changes if c > 0),
        "down": sum(1 for c in changes if c < 0),
        "avg": (sum(changes) / len(changes)) if changes else None,
    }
