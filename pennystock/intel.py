# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Company intelligence for the company and calendar pages: owners, planned sales, short interest,
customer concentration, industry comparison and upcoming report dates.

ALL OF THIS IS EXTRA INFORMATION. None of it affects signals (the rules K10-2026-11-22 are frozen),
and it has not been tested on 25 years of data. Every term links to the Learning Centre.
"""

import datetime as dt
import json
import statistics

from .db import db

SEC_INDEX = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{full}-index.htm"


def _link(cik: int, acc: str) -> str:
    return SEC_INDEX.format(cik=cik, acc=acc.replace("-", ""), full=acc)


def _shares(conn, cik: int):
    r = conn.execute("SELECT shares, ticker, last_close FROM company_metrics WHERE cik = ?", (cik,)).fetchone()
    return (r[0], r[1], r[2]) if r else (None, None, None)


# ---------- owners ----------

def ownership(conn, cik: int, today: dt.date = None) -> dict:
    today = today or dt.date.today()
    shares, _t, price = _shares(conn, cik)
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM holder_filings WHERE cik = ? ORDER BY filed DESC, accession DESC", (cik,))]
    holders, seen = [], set()
    for r in rows:
        if r["kind"] not in ("13D", "13G"):
            continue
        key = (r["filer"] or r["accession"]).strip().lower()
        if key in seen:
            continue   # only the owner's latest filing
        seen.add(key)
        r["url"] = _link(cik, r["accession"])
        r["amend"] = r["form"].endswith("/A")
        holders.append(r)
    d365 = (today - dt.timedelta(days=365)).isoformat()
    d90 = (today - dt.timedelta(days=90)).isoformat()
    sales = []
    for r in rows:
        if r["kind"] == "144" and r["filed"] >= d365:
            r["url"] = _link(cik, r["accession"])
            r["pct_shares"] = (r["shares"] / shares * 100) if r["shares"] and shares else None
            sales.append(r)
    activist = [h for h in holders if h["kind"] == "13D" and h["filed"] >= d365]
    # Insider ownership from the "owned after the trade" figure of Form 4 (latest per person)
    insiders = [dict(r) for r in conn.execute(
        """
        SELECT t.owner_name, t.officer_title, t.is_director, t.is_officer, t.shares_after, t.tx_date
        FROM insider_trades t
        JOIN (SELECT owner_cik, MAX(tx_date) AS d FROM insider_trades
              WHERE issuer_cik = ? AND shares_after IS NOT NULL GROUP BY owner_cik) last
          ON last.owner_cik = t.owner_cik AND last.d = t.tx_date
        WHERE t.issuer_cik = ? AND t.shares_after > 0
        GROUP BY t.owner_cik ORDER BY t.shares_after DESC LIMIT 10
        """, (cik, cik))]
    for i in insiders:
        i["pct"] = (i["shares_after"] / shares * 100) if shares else None
    known = sum(h["pct"] or 0 for h in holders) + sum(i["pct"] or 0 for i in insiders if i["pct"])
    return {
        "holders": holders[:15], "sales": sales[:15], "activist": activist, "insiders": insiders,
        "sales_90_value": sum(r["value"] or 0 for r in sales if r["filed"] >= d90),
        "sales_90_n": sum(1 for r in sales if r["filed"] >= d90),
        "known_pct": min(known, 100.0) if known else None, "price": price,
    }


# ---------- short interest ----------

def short_info(conn, cik: int) -> dict:
    shares, ticker, _p = _shares(conn, cik)
    if not ticker:
        return None
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM short_interest WHERE ticker = ? ORDER BY settle_date DESC LIMIT 12", (ticker,))]
    if not rows:
        return None
    last = rows[0]
    pct = (last["short_qty"] / shares * 100) if shares and last["short_qty"] is not None else None
    trend = None
    if len(rows) >= 7 and rows[6]["short_qty"]:
        trend = (last["short_qty"] / rows[6]["short_qty"] - 1) * 100   # about 3 months ago
    days = last["days_cover"] if last["days_cover"] is not None and last["days_cover"] < 900 else None
    if pct is not None and pct >= 10 or (days or 0) >= 7:
        level, text = "🟡", ("A lot of short selling: many professionals expect the price to fall. If the news is "
                             "good, buybacks can push the price up fast (a short squeeze), but short sellers "
                             "often know something: find out what.")
    elif pct is not None and pct < 2:
        level, text = "ℹ️", "Little short selling: nobody is betting significantly on a fall."
    else:
        level, text = "ℹ️", "A normal amount of short selling."
    return {"last": last, "pct": pct, "days": days, "trend": trend, "history": list(reversed(rows)),
            "level": level, "text": text}


# ---------- customer concentration ----------

def customers(conn, cik: int) -> dict:
    r = conn.execute("SELECT * FROM customer_notes WHERE cik = ?", (cik,)).fetchone()
    if not r:
        return None
    r = dict(r)
    r["sentences"] = json.loads(r["sentences"] or "[]")
    r["url"] = _link(cik, r["accession"]) if r["accession"] else None
    mp = r["max_pct"]
    if not r["sentences"]:
        r["level"], r["text"] = "ℹ️", ("No mention of a single customer's share of sales was found in the report. "
                                       "Usually that means no customer accounts for more than 10%.")
    elif mp is not None and mp >= 25:
        r["level"], r["text"] = "🟡", (f"Largest share mentioned {mp:.0f}%: losing one customer could cut "
                                       "sales a lot. Check whether the contract is long and who the customer is.")
    else:
        r["level"], r["text"] = "ℹ️", ("Customer shares are mentioned, but none above a quarter of sales. Read the sentences: "
                                       "the percentage may also refer to receivables, for example.")
    return r


# ---------- warrants ----------

LEVEL_ORDER = {"🔴": 0, "🟡": 1, "ℹ️": 2, "✅": 3}


def _px(v) -> str:
    return "$" + (f"{v:.2f}" if v >= 1 else f"{v:.3f}")


def _cnt(n) -> str:
    from . import fmt
    return f"{n / 1e6:.1f}M" if n >= 1e6 else fmt.num(n)


def _ladder(ratio: float) -> str:
    """Where the exercise price sits on the sell ladder of rule E, calculated from the current price."""
    if ratio < 1:
        return "already below the current price"
    steps = [2, 4, 8, 16, 32]
    if ratio < 2:
        return "before the first sell level (2×)"
    for lo, hi in zip(steps, steps[1:]):
        if ratio < hi:
            return f"between the {lo}× and {hi}× sell levels of rule E"
    return "above 32×, far from every sell level"


def warrants(conn, cik: int) -> dict:
    """Number, exercise price and terms of warrants as a plain-language assessment: what they mean for this stock."""
    from . import fmt
    r = conn.execute("SELECT * FROM warrant_notes WHERE cik = ?", (cik,)).fetchone()
    if not r:
        return None
    r = dict(r)
    x = json.loads(r["xbrl"] or "{}")
    terms = set(json.loads(r["terms"] or "[]"))
    pairs = json.loads(r["pairs"] or "[]")
    r["sentences"] = json.loads(r["sentences"] or "[]")
    r["url"] = _link(cik, r["accession"]) if r["accession"] else None
    shares, _t, price = _shares(conn, cik)

    # Count and price: financial data first, otherwise the largest batch mentioned in the text
    count = x.get("outstanding") or x.get("called")
    strike = x.get("price")
    r["source"] = "financial statement data" if count else None
    if pairs and (not count or not strike):
        big = max(pairs, key=lambda p: p[0])
        if not count:
            count, r["source"] = big[0], "report text (largest batch mentioned)"
        if not strike:
            strike = big[1]
    r["count"], r["strike"], r["price"] = count, strike, price
    r["pct"] = (count / shares * 100) if count and shares else None
    r["ratio"] = (strike / price) if strike and price else None
    r["cash"] = (count * strike) if count and strike else None
    r["cash_pct"] = (r["cash"] / (shares * price) * 100) if r["cash"] and shares and price else None

    lines = []
    if not r["mentions"] and not count:
        lines.append(("✅", "The report does not mention warrants. No dilution from this direction."))
    if "alt_cashless" in terms:
        lines.append(("🔴", "The report mentions \"alternative cashless exercise\": the warrant can be exchanged for shares "
                            "without paying anything. This is a typical term of toxic financing: many new shares "
                            "can appear without the company receiving any money."))
    if "ratchet" in terms:
        lines.append(("🔴", "The exercise price can fall when the stock falls (a ratchet, i.e. price protection). The financier benefits "
                            "from a falling price, and every fall adds dilution. Read the sentences below."))
    if "prefunded" in terms:
        lines.append(("🟡", "Pre-funded warrants: the exercise price is almost $0, so they are effectively shares "
                            "that do not yet show in the share count. The dilution has already happened even if the figure does not show it."))
    if "inducement" in terms:
        lines.append(("🟡", "The company has induced holders to exercise warrants (inducement), usually by lowering the "
                            "price or giving new warrants in exchange. A quick way to raise money, but it dilutes."))
    if count and r["pct"] is not None:
        pct, where = r["pct"], (_ladder(r["ratio"]) if r["ratio"] else None)
        hint = f" The exercise price {_px(strike)} is {where}." if where else ""
        if r["ratio"] is not None and r["ratio"] < 1 and pct >= 10:
            lines.append(("🟡", f"Warrants equal {pct:.0f}% of the share count and are already in the money (exercise price "
                                f"{_px(strike)} is below the price {_px(price)}). Holders can subscribe for new shares and "
                                "sell them at any time. This weighs on the price."))
        elif pct >= 20 and r["ratio"] is not None and r["ratio"] <= 4:
            lines.append(("🟡", f"Warrants equal {pct:.0f}% of the share count.{hint} As the price approaches the exercise price, "
                                "new shares come to the market and the rise may stall there."))
        elif pct >= 20:
            lines.append(("ℹ️", f"Warrants equal {pct:.0f}% of the share count, but they are far from the current price.{hint} "
                                "They do not limit a near-term rise, but they dilute if the price ever gets there."))
        elif pct >= 5:
            lines.append(("ℹ️", f"Warrants equal {pct:.0f}% of the share count: a moderate amount.{hint}"))
        else:
            pct_s = f"{pct:.1f}"
            lines.append(("✅", f"Warrants equal only {pct_s}% of the share count, so the effect is small."))
        if r["cash"] and r["cash_pct"] is not None and r["ratio"] is not None and r["ratio"] <= 4:
            lines.append(("ℹ️", f"If every warrant were exercised for cash, the company would receive about {fmt.usd(r['cash'])} "
                                f"({r['cash_pct']:.0f}% of the current market cap). The money stays in the company, but there will be "
                                "more shares."))
    elif r["mentions"]:
        lines.append(("ℹ️", f"The report mentions warrants {r['mentions']} times, but the number could not be read "
                            "automatically. Read the sentences below."))
    if "liability" in terms:
        lines.append(("ℹ️", "Warrants are recorded as a liability (warrant liability). Changes in their value swing earnings: "
                            "the result can look good or bad just because the price moved. Look at operating "
                            "cash flow instead."))
    if "redeem" in terms:
        lines.append(("ℹ️", "The company can redeem the warrants for $0.01 once the price rises enough. Holders then "
                            "have to subscribe for shares at once or lose their warrants."))
    lines.sort(key=lambda l: LEVEL_ORDER.get(l[0], 9))
    r["lines"] = lines
    r["level"] = lines[0][0] if lines else "ℹ️"
    r["headline"] = {
        "🔴": "Dangerous financing terms: the dilution risk is high. Read this before you decide.",
        "🟡": "Warrants may weigh on the price or limit the rise. Take note.",
        "ℹ️": "There are warrants, but no alarming terms.",
        "✅": "No meaningful dilution risk from warrants.",
    }[r["level"]]
    return r


SHELF_FORMS = ("S-3", "S-3ASR", "F-3", "F-3ASR")
REG_FORMS = ("S-1", "F-1")
PROSPECTUS = ("424B1", "424B2", "424B3", "424B4", "424B5", "424B7")


def offerings(conn, cik: int, today: dt.date = None) -> dict:
    """Share offerings and readiness for them from the SEC filing list: shelf registration, S-1, prospectuses (424B) and 8-K 3.02."""
    today = today or dt.date.today()
    d90, d365 = (today - dt.timedelta(days=90)).isoformat(), (today - dt.timedelta(days=365)).isoformat()
    d3y = (today - dt.timedelta(days=3 * 365)).isoformat()
    rows = [dict(r) for r in conn.execute(
        "SELECT accession, form, filed, items FROM sub_filings WHERE cik = ? AND filed >= ? ORDER BY filed DESC",
        (cik, d3y))]
    shelf = next((r for r in rows if r["form"] in SHELF_FORMS), None)
    reg = [r for r in rows if r["form"] in REG_FORMS and r["filed"] >= d365]
    pro = [r for r in rows if r["form"] in PROSPECTUS and r["filed"] >= d365]
    u302 = [r for r in rows if r["form"].startswith("8-K") and r["filed"] >= d365
            and "3.02" in (r["items"] or "").split(",")]
    recent = [r for r in pro + reg + u302 if r["filed"] >= d90]
    lines = []
    if recent:
        last = max(recent, key=lambda r: r["filed"])
        lines.append(("🔴", f"Recent share offering: latest filing {last['form']} {_date(last['filed'])}. New shares have "
                            "come to the market within the last 90 days, and their buyers often sell quickly."))
    elif pro or reg or u302:
        lines.append(("🟡", f"Share offerings over the last year: {len(pro)} prospectuses (424B), {len(reg)} registrations "
                            f"(S-1/F-1) and {len(u302)} private placements (8-K 3.02). The company finances its operations "
                            "with shares, so more may come."))
    if shelf:
        until = (dt.date.fromisoformat(shelf["filed"]) + dt.timedelta(days=3 * 365))
        lines.append(("ℹ️", f"Effective shelf registration ({shelf['form']} {_date(shelf['filed'])}, valid until about "
                            f"{until:%Y-%m}). The company can sell shares quickly without a new "
                            "approval. It is readiness, not an offering yet."))
    if not lines:
        lines.append(("✅", "No share offerings within the last year and no effective shelf registration."))
    filings = [dict(r, url=_link(cik, r["accession"]), label=r["form"] if not r["form"].startswith("8-K") else "8-K 3.02")
             for r in sorted(pro + reg + u302 + ([shelf] if shelf else []), key=lambda r: r["filed"], reverse=True)][:8]
    return {"lines": lines, "filings": filings, "shelf": shelf}


def _date(iso: str) -> str:
    return iso[:10] if iso else "–"


def _conv_lines(conv: dict, price) -> list:
    from . import fmt
    if not conv or not conv.get("mentions"):
        return []
    lines = []
    if conv.get("variable"):
        lines.append(("🔴", "A convertible note whose conversion price follows the stock price (e.g. 80% of the lowest price). This is "
                            "toxic financing: the lower the price goes, the more shares the creditor gets, and "
                            "they often sell them at once. The price can drift down for months."))
    prices, amt = conv.get("prices") or [], conv.get("principal")
    if prices:
        lo = min(prices)
        ratio = (lo / price) if price else None
        amt_s = f"about {fmt.usd(amt)}, " if amt else ""
        if ratio is not None and ratio <= 1:
            lines.append(("🟡", f"Convertible notes ({amt_s}conversion price {_px(lo)}) with a conversion price below the current price "
                                f"{_px(price)}: the debt can turn into shares at any time."))
        else:
            where = f" = {ratio:.1f}× the current price" if ratio else ""
            lines.append(("ℹ️", f"Convertible notes ({amt_s}conversion price {_px(lo)}{where}). They turn into shares only if "
                                "the price rises to the conversion price."))
    elif not conv.get("variable"):
        lines.append(("ℹ️", f"The report mentions convertible notes {conv['mentions']} times, but the conversion price could not be "
                            "read automatically. Read the sentences."))
    return lines


def _atm_lines(atm: dict, mcap) -> list:
    from . import fmt
    if not atm or not atm.get("mentions"):
        return []
    cap, rem = atm.get("capacity"), atm.get("remaining")
    size = ""
    if rem is not None:
        size = f" About {fmt.usd(rem)} left" + (f" ({rem / mcap * 100:.0f}% of market cap)." if mcap else ".")
    elif cap:
        size = f" Program size up to {fmt.usd(cap)}" + (f" ({cap / mcap * 100:.0f}% of market cap)." if mcap else ".")
    return [("🟡", "ATM program: the company can sell new shares directly into the market every day at the market price, which "
                   "quietly weighs on the price." + size)]


def dilution(conn, cik: int) -> dict:
    """Dilution threat at a glance: warrants, offerings and readiness, ATM program and convertible notes."""
    w = warrants(conn, cik)
    off = offerings(conn, cik)
    shares, _t, price = _shares(conn, cik)
    mcap = shares * price if shares and price else None
    conv = json.loads(w["conv"]) if w and w.get("conv") else None
    atm = json.loads(w["atm"]) if w and w.get("atm") else None
    off_lines = off["lines"] + _atm_lines(atm, mcap)
    conv_lines = _conv_lines(conv, price)
    if w is not None and conv is not None and not conv_lines:
        conv_lines = [("✅", "The report does not mention convertible notes.")]
    parts = [l for l, _t in (w["lines"] if w else [])] + [l for l, _t in off_lines] + [l for l, _t in conv_lines]
    parts = [p for p in parts if p != "✅"] or ["✅"]
    level = min(parts, key=lambda l: LEVEL_ORDER.get(l, 9))
    headline = {
        "🔴": "Dilution risk is high: there are serious signs in financing terms or recent offerings. Read this before deciding.",
        "🟡": "There has been or may be dilution. Take it into account when you estimate the upside.",
        "ℹ️": "There are dilutive instruments, but no alarming signs.",
        "✅": "No meaningful dilution risk in sight.",
    }[level]
    off_lines.sort(key=lambda l: LEVEL_ORDER.get(l[0], 9))
    conv_lines.sort(key=lambda l: LEVEL_ORDER.get(l[0], 9))
    return {"level": level, "headline": headline, "warr": w, "off": dict(off, lines=off_lines),
            "conv": dict(conv or {}, lines=conv_lines), "atm": atm}


# ---------- home page: research these first ----------

def focus_list(conn, limit: int = 40) -> list:
    """Open signals and the watchlist: companies with something to check before a buying decision, most serious first.
    Gathers sections of the company page (dilution, customers, short interest, AI). Does not affect signals."""
    from . import ai
    rows = conn.execute(
        """
        SELECT s.cik, MAX(s.id) AS sid, 1 AS sig FROM signals s
        WHERE s.status IN ('waiting', 'open') AND s.track = 'X' GROUP BY s.cik
        UNION ALL
        SELECT w.cik, NULL, 0 FROM watchlist w
        """).fetchall()
    scope = {}
    for r in rows:
        cur = scope.setdefault(r["cik"], {"sid": None, "sig": False})
        if r["sig"]:
            cur["sid"], cur["sig"] = r["sid"], True
    out = []
    for cik, meta in scope.items():
        _s, ticker, _p = _shares(conn, cik)
        if not ticker:
            continue
        found = []
        try:
            d = dilution(conn, cik)
            if d["level"] in ("🔴", "🟡"):
                worst = [t for sec in (d["warr"]["lines"] if d["warr"] else [], d["off"]["lines"], d["conv"]["lines"])
                         for l, t in sec if l == d["level"]]
                found.append((d["level"], (worst[0] if worst else d["headline"]).split(". ")[0] + ".", "dilution",
                              "Dilution"))
        except Exception:   # noqa: BLE001 - one section does not break the list
            pass
        try:
            cu = customers(conn, cik)
            if cu and cu["level"] == "🟡":
                found.append(("🟡", f"One customer is about {cu['max_pct']:.0f}% of sales.", "customers", "Customers"))
        except Exception:   # noqa: BLE001
            pass
        try:
            sh = short_info(conn, cik)
            if sh and sh["level"] == "🟡":
                pct = f"{sh['pct']:.0f}% of shares" if sh["pct"] is not None else f"days to cover {sh['days']:.0f}"
                found.append(("🟡", f"A lot of short selling ({pct}).", "short", "Short interest"))
        except Exception:   # noqa: BLE001
            pass
        try:
            a = ai.company(conn, cik)
            gc = next((x for x in (a or {}).get("answers", []) if x.get("key") == "going_concern"), None)
            if gc:
                found.append(("🔴", "The AI found a going concern doubt in the report: "
                                    + (gc.get("answer") or "")[:140], "ai", "AI analysis"))
        except Exception:   # noqa: BLE001
            pass
        for level, text, anchor, src in found:
            out.append({"cik": cik, "ticker": ticker, "sid": meta["sid"], "signal": meta["sig"], "level": level,
                        "text": text, "anchor": anchor, "src": src})
    out.sort(key=lambda x: (LEVEL_ORDER.get(x["level"], 9), not x["signal"], x["ticker"]))
    return out[:limit]


# ---------- calendar ----------

GROUPS = [
    ("10q", ("10-Q",), "Quarterly report (10-Q)", "report-calendar"),
    ("10k", ("10-K", "10-KT"), "Annual report (10-K)", "report-calendar"),
    ("20f", ("20-F", "40-F"), "Annual report (20-F/40-F)", "report-calendar"),
    ("def14a", ("DEF 14A",), "Proxy statement (DEF 14A)", "shareholder-meeting"),
]


def _weekday(d: dt.date) -> dt.date:
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d


def calendar(conn, cik: int, today: dt.date = None, ahead: int = 120) -> list:
    """Estimated upcoming events: last year's corresponding filing + 364 days (same weekday).
    Companies usually publish reports at the same time of year, so the estimate is often within a week."""
    today = today or dt.date.today()
    rows = [dict(r) for r in conn.execute(
        "SELECT accession, form, filed, report_date, items FROM sub_filings WHERE cik = ? AND filed >= ?",
        (cik, (today - dt.timedelta(days=400 + ahead)).isoformat()))]
    out = []
    groups = GROUPS + [("earn", None, "Earnings release (8-K 2.02)", "earnings-release")]
    for key, forms, label, anchor in groups:
        if forms is None:
            fl = [r for r in rows if r["form"].startswith("8-K") and "2.02" in (r["items"] or "")]
        else:
            fl = [r for r in rows if r["form"] in forms]
        for r in fl:
            filed = dt.date.fromisoformat(r["filed"][:10])
            expected = _weekday(filed + dt.timedelta(days=364))
            if not (today - dt.timedelta(days=21) <= expected <= today + dt.timedelta(days=ahead)):
                continue
            # Has this round's filing already arrived? (same type within 45 days before the estimate or after it)
            done = [x for x in fl if dt.date.fromisoformat(x["filed"][:10]) >= expected - dt.timedelta(days=45)
                    and x["accession"] != r["accession"]]
            if done:
                continue
            if any(e["key"] == key and abs((e["date"] - expected).days) < 30 for e in out):
                continue
            out.append({"key": key, "date": expected, "label": label, "anchor": anchor,
                        "late": expected < today - dt.timedelta(days=7),
                        "basis": f"last year {filed.isoformat()}"})
    return sorted(out, key=lambda e: e["date"])


def calendar_page(today: dt.date = None) -> dict:
    """Calendar page: upcoming events of open-signal and watchlist companies."""
    today = today or dt.date.today()
    with db() as conn:
        cos = {}
        for r in conn.execute("SELECT cik, ticker, name FROM signals WHERE status IN ('waiting', 'open')"):
            cos.setdefault(r["cik"], {"cik": r["cik"], "ticker": r["ticker"], "name": r["name"], "src": set()})["src"].add("signal")
        for r in conn.execute("SELECT w.cik, m.ticker, m.name FROM watchlist w LEFT JOIN company_metrics m ON m.cik = w.cik"):
            cos.setdefault(r["cik"], {"cik": r["cik"], "ticker": r["ticker"], "name": r["name"], "src": set()})["src"].add("watch")
        events = []
        for c in cos.values():
            for e in calendar(conn, c["cik"], today):
                events.append({**e, **{k: c[k] for k in ("cik", "ticker", "name")}, "src": sorted(c["src"])})
    events.sort(key=lambda e: (e["date"], e["ticker"] or ""))
    weeks = {}
    for e in events:
        if e["late"]:
            continue
        monday = e["date"] - dt.timedelta(days=e["date"].weekday())
        weeks.setdefault(monday, []).append(e)
    return {"weeks": sorted(weeks.items()), "late": [e for e in events if e["late"]], "n_companies": len(cos),
            "today": today}


def weekly_digest() -> None:
    """On Mondays to the signals channel: report dates of this and next week. Own companies only."""
    from . import notify
    cp = calendar_page()
    today = cp["today"]
    lines = []
    for monday, evs in cp["weeks"]:
        if monday > today + dt.timedelta(days=13):
            break
        for e in evs:
            lines.append(f"**{e['ticker']}** {e['date']:%m-%d} {e['label']}")
    if not lines:
        return
    notify.safe_send("signals", embeds=[{
        "title": "📅 Upcoming report dates (2 weeks)",
        "description": "\n".join(lines[:30]) + "\n\nEstimated from last year's filing dates. All: Calendar page.",
        "color": 0x2A78D6,
    }])


# ---------- industry comparison ----------

def _metric_rows(conn, where: str, params: tuple) -> list:
    return [dict(r) for r in conn.execute(
        f"""
        SELECT m.cik, m.ticker, m.name, m.market_cap, m.pb, m.fcf_ttm, m.revenue_ttm, m.ebit_ttm, m.net_income_ttm,
               m.assets, m.liabilities, m.assets_current, m.liabilities_current, m.revenue_growth, m.dilution_pct
        FROM company_metrics m JOIN company_info i ON i.cik = m.cik
        WHERE m.active = 1 AND m.market_cap > 0 AND {where}
        """, params)]


def _div(a, b):
    return a / b if a is not None and b not in (None, 0) else None


METRICS = [
    # key, title, calculation, direction ("low" = smaller is better), glossary anchor, format
    ("pb", "P/B", lambda m: m["pb"] if m["pb"] and m["pb"] > 0 else None, "low", "pb", "x"),
    ("pfcf", "P/FCF", lambda m: _div(m["market_cap"], m["fcf_ttm"]) if (m["fcf_ttm"] or 0) > 0 else None, "low", "pfcf", "x"),
    ("fcfy", "FCF yield", lambda m: _div(m["fcf_ttm"], m["market_cap"]), "high", "pfcf", "pct"),
    ("ps", "P/S", lambda m: _div(m["market_cap"], m["revenue_ttm"]) if (m["revenue_ttm"] or 0) > 0 else None, "low", "ps", "x"),
    ("ebitm", "Operating margin", lambda m: _div(m["ebit_ttm"], m["revenue_ttm"]) if (m["revenue_ttm"] or 0) > 0 else None, "high", "margins", "pct"),
    ("nim", "Net margin", lambda m: _div(m["net_income_ttm"], m["revenue_ttm"]) if (m["revenue_ttm"] or 0) > 0 else None, "high", "margins", "pct"),
    ("debt", "Liabilities / assets", lambda m: _div(m["liabilities"], m["assets"]), "low", "leverage", "pct"),
    ("cr", "Current ratio", lambda m: _div(m["assets_current"], m["liabilities_current"]), "high", "liquidity-ratio", "x"),
    ("revg", "Revenue growth", lambda m: m["revenue_growth"], "mid", "growth", "pct"),
    ("dil", "Share count change", lambda m: (m["dilution_pct"] / 100) if m["dilution_pct"] is not None else None, "low", "dilution", "pct"),
    ("mcap", "Market cap", lambda m: m["market_cap"], "mid", "market-cap", "usd"),
]


def peers(conn, cik: int, today: dt.date = None) -> dict:
    today = today or dt.date.today()
    info = conn.execute("SELECT sic, sic_desc FROM company_info WHERE cik = ?", (cik,)).fetchone()
    if not info or not info["sic"]:
        return None
    sic = str(info["sic"])
    rows = _metric_rows(conn, "i.sic = ?", (sic,))
    level, label = "4", f"{info['sic_desc'] or 'industry'} (SIC {sic})"
    if len(rows) < 8:
        rows = _metric_rows(conn, "substr(i.sic, 1, 2) = ?", (sic[:2],))
        level, label = "2", f"wider industry group (SIC {sic[:2]}xx), because the exact industry has fewer than 8 companies"
    own = next((r for r in rows if r["cik"] == cik), None)
    if not own or len(rows) < 5:
        return {"n": len(rows), "label": label, "items": [], "note": "Too few companies to compare."}
    items = []
    for key, title, fn, direction, anchor, fmt in METRICS:
        vals = [v for v in (fn(r) for r in rows) if v is not None]
        mine = fn(own)
        if mine is None or len(vals) < 5:
            continue
        below = sum(1 for v in vals if v < mine) / len(vals) * 100
        better = (100 - below) if direction == "low" else below if direction == "high" else None
        items.append({"key": key, "title": title, "value": mine, "median": statistics.median(vals), "n": len(vals),
                      "below": below, "better": better, "anchor": anchor, "fmt": fmt, "direction": direction})
    ciks = [r["cik"] for r in rows]
    marks = ",".join("?" * len(ciks))
    passed = conn.execute(f"SELECT COUNT(*) FROM track_screen WHERE track = 'X' AND passed = 1 AND cik IN ({marks})",
                          ciks).fetchone()[0]
    buyers = conn.execute(
        f"SELECT COUNT(DISTINCT issuer_cik) FROM insider_trades WHERE tx_code = 'P' AND tx_date >= ? AND issuer_cik IN ({marks})",
        ((today - dt.timedelta(days=90)).isoformat(), *ciks)).fetchone()[0]
    pbs = [r["pb"] for r in rows if r["pb"] and r["pb"] > 0]
    med_pb = statistics.median(pbs) if pbs else None
    notes = []
    if med_pb is not None and med_pb < 1:
        notes.append(f"The median P/B of the whole industry is {med_pb:.2f}: pricing below book value "
                     "is common in this industry (e.g. banks and mortgage REITs), so "
                     "a low P/B alone does not make the company exceptionally cheap.")
    if passed >= max(3, len(rows) * 0.15):
        notes.append(f"{passed} companies in the industry pass the Tenbagger Screen now: the whole industry may be in distress, "
                     "not just this company. Find out what is weighing on it.")
    return {"n": len(rows), "label": label, "level": level, "items": items, "passed": passed, "buyers": buyers,
            "median_pb": med_pb, "notes": notes, "note": None,
            "scope": "The comparison covers listed companies in the same industry whose financial data the system collects "
                     "(stocks under $5 and companies with insider trades), so mostly small companies."}


# ---------- live chart ----------

TV_PREFIX = {"NASDAQ": "NASDAQ", "NYSE": "NYSE", "NYSE American": "AMEX"}


def tv_symbol(conn, cik: int):
    r = conn.execute("SELECT ticker, exchange FROM securities WHERE cik = ? AND is_common = 1 "
                     "ORDER BY active DESC, length(ticker) LIMIT 1", (cik,)).fetchone()
    if not r:
        return None
    pre = TV_PREFIX.get(r["exchange"] or "")
    return f"{pre}:{r['ticker']}" if pre else r["ticker"]


def company(cik: int) -> dict:
    """All intelligence sections of the company page at once. An error in one section does not break the page."""
    from . import ai
    out = {}
    with db() as conn:
        for key, fn in (("own", lambda: ownership(conn, cik)), ("short", lambda: short_info(conn, cik)),
                        ("cust", lambda: customers(conn, cik)), ("dil", lambda: dilution(conn, cik)),
                        ("cal", lambda: calendar(conn, cik)),
                        ("peers", lambda: peers(conn, cik)), ("tv", lambda: tv_symbol(conn, cik)),
                        ("ai", lambda: ai.company(conn, cik))):
            try:
                out[key] = fn()
            except Exception:   # noqa: BLE001 - extra information, the page works without it
                out[key] = None
    return out
