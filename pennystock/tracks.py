# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Tenbagger Screen (K10): the only signal of Pennystock Tool. Frozen rules, see docs/RULES.md.

Insider buys and 13D filings are shown in a signal as extra information (Context), but they do not
affect the signal.
"""

import bisect
import datetime as dt
import json
from collections import defaultdict

from . import config, fmt, metrics, strategy
from .db import db
from .factors import Regime, load_prices, technicals

TRACKS = {
    "X": {"name": "Tenbagger Screen", "title": "Tenbagger Screen (main signal)", "icon": "◎", "backtest": False,
          "intro": "A company under $5 with positive free cash flow, P/B below 1, a price near its one-year low "
                   "and a market cap below $500M. Tested on 25 years of data (QuantConnect, 2000–2025).",
          "groups": {}, "pure": "all under $5"},
}

# Rules FROZEN on 2026-11-22 (docs/RULES.md). Change only for a clear bug or on the basis of at least
# 12 months of live data, and then change the version and document it.
RULES_VERSION = "K10-2026-11-22"
K10_MAX_MCAP = 500e6
K10_MIN_DOLLAR_VOL = 100_000
K10_LOW_BAND = 1.25        # price at most 25% above the 12-month low (closes at the start of each month)
K10_DEDUPE_DAYS = 365      # same company again after a year at the earliest
# Study 05: revenue growth above 37%/yr hurt the result in ALL three periods
# (24-month median 2000s +56% vs +69%, 2010s +18% vs +27%, 2020s -42% vs -6%). Missing growth is allowed.
K10_MAX_REV_GROWTH = 0.37
# Study 05: the screen worked best when the penny market had fallen over 25% in 12 months (information, not a condition)
MKT_CRASH_12M = -0.25

ACTIVIST_FORMS = ("SC 13D", "SCHEDULE 13D")   # original filings only, no /A amendments
DEDUPE = {"X": K10_DEDUPE_DAYS}   # same company again after this many days at the earliest
INSIDER_DAYS, ACTIVIST_DAYS = 90, 180


# ---------- 13D filings ----------

def _issuer_ciks(conn) -> set:
    ciks = {r[0] for r in conn.execute("SELECT DISTINCT cik FROM securities WHERE is_common = 1 AND cik IS NOT NULL")}
    ciks |= {r[0] for r in conn.execute("SELECT DISTINCT issuer_cik FROM insider_trades WHERE issuer_cik > 0")}
    return ciks


def activist_events(conn, since: str = "0000-00-00") -> list:
    """New 13D filings. Subject company = the party of the filing that is a listed company; others are filers."""
    issuers = _issuer_ciks(conn)
    by_acc = defaultdict(lambda: {"parties": []})
    marks = ",".join("?" * len(ACTIVIST_FORMS))
    for r in conn.execute(
        f"SELECT f.accession, f.filed, f.path, p.cik, p.company FROM filings f "
        f"JOIN filing_parties p ON p.accession = f.accession "
        f"WHERE f.form IN ({marks}) AND f.filed >= ? ORDER BY f.filed", (*ACTIVIST_FORMS, since)):
        e = by_acc[r["accession"]]
        e["filed"], e["path"] = r["filed"], r["path"]
        e["parties"].append((r["cik"], r["company"]))
    out = []
    for acc, e in by_acc.items():
        subjects = [p for p in e["parties"] if p[0] in issuers]
        if len(subjects) != 1:
            continue   # the subject is not a tracked listed company or is ambiguous
        filers = [p[1] for p in e["parties"] if p[0] != subjects[0][0]]
        out.append({"cik": subjects[0][0], "filed": e["filed"], "accession": acc, "path": e["path"],
                    "filers": filers or ["?"]})
    out.sort(key=lambda x: x["filed"])
    return out


class Context:
    """Preloaded information on insider buys and 13D filings (only information public at the time is used)."""

    def __init__(self, conn):
        self.ins = defaultdict(list)
        for r in conn.execute(
            "SELECT issuer_cik, filed FROM insider_trades WHERE tx_code = 'P' AND price > 0 AND shares > 0 "
            "AND issuer_cik > 0 AND price < 1000 AND shares * price < 50000000 ORDER BY filed"):
            self.ins[r[0]].append(r[1])
        self.events = activist_events(conn)
        self.act = defaultdict(list)
        for e in self.events:
            self.act[e["cik"]].append(e)

    def insider_buys(self, cik, as_of: str, days: int) -> int:
        lo = (dt.date.fromisoformat(as_of) - dt.timedelta(days=days)).isoformat()
        dates = self.ins.get(cik, [])
        return bisect.bisect_right(dates, as_of) - bisect.bisect_right(dates, lo)

    def activists(self, cik, as_of: str, days: int) -> list:
        lo = (dt.date.fromisoformat(as_of) - dt.timedelta(days=days)).isoformat()
        return [e for e in self.act.get(cik, []) if lo < e["filed"] <= as_of]


def ticker_for(data: dict):
    sec = data.get("sec") or {}
    return sec.get("ticker") or data.get("last_ticker")


# ---------- evaluation ----------

def month_closes(ps, i: int) -> list:
    """Closes of the first trading days of each month over the last 12 months (as in the study)."""
    lo = (dt.date.fromisoformat(ps.dates[i]) - dt.timedelta(days=365)).isoformat()
    seen, vals = set(), []
    for j in range(max(0, i - 300), i + 1):
        d = ps.dates[j]
        if d >= lo and d[:7] not in seen:
            seen.add(d[:7])
            vals.append(ps.c[j])
    return vals


def evaluate_k10(conn, cik: int, as_of: dt.date, data: dict, ps, regime: str, ctx) -> dict:
    """Tenbagger Screen: a buy signal when all the studied conditions are met."""
    a = as_of.isoformat()
    res = {"cik": cik, "track": "X", "as_of": a, "ticker": ps.ticker if ps else None, "eligible": False,
           "passed": False, "signal": False, "score": None, "grade": None, "regime": regime, "threshold": 0,
           "rejections": [], "reasons": [], "levels": None, "metrics": None, "tech": None, "buyers": [],
           "ratio": None, "activists": [], "notes": []}
    i = ps.index_on_or_before(a) if ps is not None and len(ps) else None
    if i is None or (as_of - dt.date.fromisoformat(ps.dates[i])).days > 6:
        res["rejections"].append("No fresh price data")
        return res
    t = technicals(ps, i)
    price = t["close"]
    m = metrics.compute_one(conn, cik, as_of, data=data, price={"close": price, "date": ps.dates[i]})
    res["metrics"], res["tech"] = m, t
    mcap, fcf, pb = m.get("market_cap"), m.get("fcf_ttm"), m.get("pb")
    closes = month_closes(ps, i)
    low12 = min(closes + [price]) if closes else None
    # Data check: the study used cleaned Morningstar data, we have raw SEC data.
    # Market cap = last reported share count x today's price, so an old share count or a
    # split after the report produces impossible figures (e.g. FCF yield 2,000%, P/B 0.02).
    sd = m.get("shares_date")
    stale = any(f["flag"] in ("stale_financials", "no_financials") for f in m["flags"])
    # Annual filers (20-F/40-F) report the share count once a year: limit 550 days (a
    # reconciliation fix: e.g. DSX was rejected as stale just before its new annual report)
    annual = any((f.get("form") or "").startswith(("20-F", "40-F")) for f in (data.get("filings") or [])[:40])
    shares_recent = bool(sd) and (as_of - dt.date.fromisoformat(sd[:10])).days <= (550 if annual else 400)
    chg = m.get("dilution_pct")
    # Danger flags: in a 2-year test on SEC data the names rejected because of these did worse in
    # both periods. QuantConnect has no SEC filings, so they are
    # checked here. Example: an S-3 right after a price collapse = an offering and dilution are coming.
    # Study 06 (QuantConnect 2000-2025): share count growth above 10%/yr hurt the screen in ALL
    # three periods (24-month median +56/+13/-45% vs +69/+27/-6% for the whole screen), so even mild
    # dilution (10-25%) blocks the signal.
    danger = [metrics.FLAG_INFO[f["flag"]][1] for f in m["flags"]
              if f["flag"] in ("offering_recent", "dilution", "dilution_mild", "late_filing")]
    data_ok = (not stale and shares_recent and (chg is None or -50 <= chg <= 100)
               and (fcf is None or not mcap or fcf <= mcap) and (pb is None or pb >= 0.10))
    checks = [
        (data_ok, "Data is reliable (recent financials, current share count, FCF ≤ market cap, P/B ≥ 0.1)"
         if data_ok else "Unreliable data: old share count, split after the report, impossible FCF yield or P/B below 0.1"),
        (0 < price < config.SCOPE_MAX_PRICE, f"Price ${price:.2f} (limit under ${config.SCOPE_MAX_PRICE:g})"),
        ((t.get("adv20") or 0) >= K10_MIN_DOLLAR_VOL, f"Daily dollar volume {fmt.usd(t.get('adv20'))} (limit $100,000)"),
        (fcf is not None and fcf > 0, f"Free cash flow 12 mo {fmt.usd(fcf)}"
         + ("" if m.get("fcf_has_capex") else " (no capex reported, operating cash flow used)")),
        (pb is not None and 0 < pb < 1, f"P/B {pb:.2f} (limit below 1)" if pb else "P/B cannot be calculated (equity missing or negative)"),
        (mcap is not None and 0 < mcap < K10_MAX_MCAP, f"Market cap {fmt.usd(mcap)} (limit below $500M)"),
        (not danger, "No recent offering, no dilution (over 10%/yr) and no late report" if not danger
         else "Danger flag: " + ", ".join(danger)),
        (m.get("revenue_growth") is None or m["revenue_growth"] <= K10_MAX_REV_GROWTH,
         "Revenue growth " + ("unknown" if m.get("revenue_growth") is None
                                  else f"{m['revenue_growth'] * 100:+.0f}%") + " (limit at most +37%/yr)"),
        (len(closes) >= 6 and low12 and price <= K10_LOW_BAND * low12,
         f"Price {((price / low12 - 1) * 100) if low12 else 0:.0f}% above the 12-month low (limit 25%)"),
    ]
    for ok, text in checks:
        (res["reasons"] if ok else res["rejections"]).append(
            {"points": 0, "text": ("✓ " if ok else "✗ ") + text, "code": None} if ok else "✗ " + text)
    res["eligible"] = res["passed"] = res["signal"] = all(ok for ok, _t in checks)
    res["data_ok"] = data_ok
    # For reconciliation (QuantConnect vs Pennystock Tool): the result of each condition. Does not affect the signal.
    res["checks"] = dict(zip(("data_ok", "price", "adv", "fcf", "pb", "mcap", "danger", "revg", "low"),
                             (bool(ok) for ok, _t in checks)))
    res["checks"]["dil"] = chg is None or chg <= 10
    res["checks"]["core"] = all(res["checks"][k] for k in ("price", "adv", "fcf", "pb", "mcap", "revg", "low", "dil"))
    res["price"] = price
    # Classification from the 25-year refinement study (study 03). Each part improved
    # the result (5-year median, rule E, 10x hits) in BOTH the 2000s and the 2010s:
    #   P/B < 0.5      -> TOP (5-year median +213% / +44% vs +113% / +39% for the whole screen)
    #   FCF yield > 25% and price < $1 add upside, but also crash risk
    fcf_yield = (fcf / mcap) if fcf and mcap else 0
    top = bool(pb is not None and pb < 0.5)
    score = 50 + (30 if top else 0) + (10 if fcf_yield > 0.25 else 0) + (10 if price < 1 else 0)
    res["score"] = score
    res["grade"] = "A" if top else "B"
    res["tier"] = "top" if top else "base"
    res["ratio"] = pb
    if top:
        res["reasons"].append({"points": 0, "text": "⭐ TOP: P/B below 0.5 (best extra condition of the 25-year test in both decades)", "code": None})
    if fcf_yield > 0.25:
        res["reasons"].append({"points": 0, "text": f"FCF yield {fcf_yield * 100:.0f}% (over 25%: more 10x hits, also more crashes)", "code": None})
    if price < 1:
        res["reasons"].append({"points": 0, "text": "Price under $1 (most 10x hits, but 16% crashed in the 2010s; risk of an exchange warning)", "code": None})
    # Flags of the rejection checks are shown as warnings (the studied rule did not use them)
    warn = strategy.hard_screen(m, t, price)
    if warn:
        res["notes"].append("Note, does not block the signal: " + " · ".join(warn[:3]))
    acts = ctx.activists(cik, a, ACTIVIST_DAYS)
    res["activists"] = [{"filed": e["filed"], "filers": e["filers"][:4]} for e in acts[-3:]]
    n_ins = ctx.insider_buys(cik, a, INSIDER_DAYS)
    if n_ins:
        res["reasons"].append({"points": 0, "text": f"Also: insiders bought within 90 days ({n_ins} filings)", "code": None})
    res["levels"] = strategy.levels(price, t, "E")
    return res


# ---------- daily signals ----------

def _row(ev, ticker, name, today, event_date=None):
    from .signals import _snapshot
    snap = _snapshot(ev)
    m = ev["metrics"] or {}
    return (ev["track"], ev["cik"], today, event_date, ticker, name, int(ev["passed"]), int(ev["signal"]),
            ev["score"], ev["ratio"], (ev["tech"] or {}).get("close"), m.get("market_cap"),
            json.dumps(snap, ensure_ascii=False, default=str))


def run_daily(trigger_days: int = 30, quiet: bool = False):
    """Morning Tenbagger Screen: the list (signals and near misses) and new signals as notifications."""
    from . import notify, signals
    today = dt.date.today()
    t_iso = today.isoformat()
    created, rows = [], []
    counts = {"X": [0, 0]}
    with db() as conn:
        market_last = conn.execute("SELECT MAX(day) FROM price_days WHERE rows > 0").fetchone()[0]
        reg = Regime(conn)
        regime = reg.at(market_last) if market_last else "neutral"
        mkt12 = reg.market12(market_last) if market_last else None
        ctx = Context(conn)
        lo = (today - dt.timedelta(days=DEDUPE["X"])).isoformat()
        block = {r[0] for r in conn.execute(
            "SELECT cik FROM signals WHERE track = 'X' AND (status IN ('waiting', 'open') OR signal_date > ?)", (lo,))}
        for (cik,) in conn.execute(
            "SELECT DISTINCT s.cik FROM securities s WHERE s.active = 1 AND s.is_common = 1 AND s.cik IS NOT NULL "
            "AND s.last_close IS NOT NULL AND s.last_close < ? "
            "AND s.cik IN (SELECT DISTINCT cik FROM facts WHERE concept IN ('equity', 'op_cf'))",
            (config.SCOPE_MAX_PRICE,)).fetchall():
            data = metrics.load_company(conn, cik)
            ticker = ticker_for(data)
            if not ticker:
                continue
            ps = load_prices(conn, ticker)
            name = ((data.get("info") or {}).get("name") or (data.get("sec") or {}).get("name") or "")
            ev = evaluate_k10(conn, cik, today, data, ps, regime, ctx)
            if mkt12 is not None and ev["signal"]:
                ev["reasons"].append({"points": 0, "code": None, "text": (
                    f"Penny market 12 mo {mkt12 * 100:+.0f}%: purchases after a crash have historically "
                    f"been the best" if mkt12 <= MKT_CRASH_12M else
                    f"Penny market 12 mo {mkt12 * 100:+.0f}% (no crash state)")})
            m = ev["metrics"] or {}
            # The list also gets the near misses: core conditions (FCF > 0 and P/B < 1) are met
            show = (ev["tech"] is not None and ev.get("data_ok") and (m.get("fcf_ttm") or 0) > 0
                    and 0 < (m.get("pb") or 0) < 1)
            if not show:
                continue
            rows.append(_row(ev, ticker, name, t_iso))
            counts["X"][0] += 1
            counts["X"][1] += int(ev["passed"])
            if ev["signal"] and cik not in block:
                conn.execute("BEGIN")
                sid = signals._create_signal(conn, ev, ticker, name, t_iso, track="X")
                conn.execute("COMMIT")
                created.append(sid)
                block.add(cik)
        conn.execute("BEGIN")
        conn.execute("DELETE FROM track_screen")
        conn.executemany(
            "INSERT OR REPLACE INTO track_screen (track, cik, as_of, event_date, ticker, name, passed, signal, score, "
            "ratio, price, market_cap, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.execute("COMMIT")

    # Notifications: every signal as its own message (quiet = one summary only, e.g. in a recalculation)
    import time as _time
    single = [] if quiet else created
    for sid in single:
        notify.safe_send(signals.signal_channel(sid), embeds=signals.signal_embeds(sid))
        _time.sleep(1.0)   # Discord rate limit: about 5 messages / 2 s per webhook
    rest_ids = created[len(single):]
    if rest_ids:
        with db() as conn:
            rest = [r[0] for r in conn.execute(
                f"SELECT ticker FROM signals WHERE id IN ({','.join('?' * len(rest_ids))})", rest_ids)]
        notify.safe_send("signals", content=f"{len(rest)} new signals: {', '.join(rest)[:1800]} ({config.PUBLIC_URL}/signals)")
    n_top = sum(1 for sid in created if signals.signal_channel(sid) == "top")
    message = (f"Tenbagger Screen: {counts['X'][0]} near (FCF > 0, P/B < 1), {counts['X'][1]} met all conditions · "
               f"{len(created)} new signals, of which {n_top} ⭐ Top")
    if mkt12 is not None:
        message += f" · penny market 12 mo {mkt12 * 100:+.0f}%" + (
            " (crash state: historically the best time for the screen)" if mkt12 <= MKT_CRASH_12M else "")
    # A tidy summary card as a notification
    with db() as conn:
        new_rows = [dict(r) for r in conn.execute(
            f"SELECT id, ticker FROM signals WHERE id IN ({','.join('?' * len(created))})", created)] if created else []
    tops = [r["ticker"] for r in new_rows if signals.signal_channel(r["id"]) == "top"]
    others = [r["ticker"] for r in new_rows if r["ticker"] not in tops]
    crash = mkt12 is not None and mkt12 <= MKT_CRASH_12M
    fields = [
        {"name": "⭐ Top", "value": (", ".join(tops)[:1000] if tops else "none new"), "inline": False},
        {"name": "◎ Tenbagger Screen", "value": (", ".join(others)[:1000] if others else "none new"), "inline": False},
        {"name": "Conditions met", "value": f"{counts['X'][1]} companies", "inline": True},
        {"name": "Near", "value": f"{counts['X'][0]} companies", "inline": True},
        {"name": "Penny market 12 mo", "value": ("–" if mkt12 is None else f"{mkt12 * 100:+.0f}%")
         + (" · crash state" if crash else ""), "inline": True},
    ]
    notify.safe_send("signals", embeds=[{
        "title": f"📊 Morning signal run · {len(created)} new signals",
        "url": f"{config.PUBLIC_URL}/signals",
        "description": ("The penny market has crashed: historically the best time for the Tenbagger Screen."
                        if crash else "Tenbagger Screen today."),
        "color": notify.BLUE,
        "fields": fields,
        "footer": {"text": f"Rules {RULES_VERSION} (frozen)"},
    }])
    return len(rows), message
