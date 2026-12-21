# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Dashboard queries."""

import datetime as dt

from . import config
from .db import db

COLLECTORS = {
    "universe": {
        "title": "Stock list",
        "source": "Nasdaq Trader + SEC",
        "what": "All stocks on Nasdaq, NYSE and NYSE American with their SEC identifiers (CIK).",
        "why": "Tells which stocks exist and which of them are common stocks.",
        "terms": [("exchanges", "Exchanges"), ("cik", "CIK"), ("other-securities", "ETF and warrant")],
    },
    "prices": {
        "title": "Daily prices",
        "source": "Massive (formerly Polygon.io), free tier",
        "what": "Daily open, high, low, close and volume of every US stock.",
        "why": "Prices decide which stocks are tracked (under $5) and are used to calculate signal returns.",
        "terms": [("ohlc", "OHLC"), ("volume", "Volume"), ("survivorship-bias", "Survivorship bias")],
    },
    "sec-filings": {
        "title": "SEC filings",
        "source": "SEC EDGAR, daily index",
        "what": "A list of every filing made to the SEC: 8-K, 10-Q, S-3, 424B, Form 4 and others.",
        "why": "Dilution, warnings and insider trades show up in filings before they show up in the price.",
        "terms": [("edgar", "EDGAR"), ("8k", "8-K"), ("prospectus", "424B")],
    },
    "form4": {
        "title": "Insider trades",
        "source": "SEC EDGAR, Form 4",
        "what": "Every insider trade in companies under $5 and in delisted companies.",
        "why": "Open-market insider buys are shown as extra information next to signals.",
        "terms": [("form4", "Form 4"), ("transaction-codes", "Transaction codes"), ("open-market-buy", "Open-market buy")],
    },
    "companies": {
        "title": "Company data and financials",
        "source": "SEC: submissions + XBRL companyfacts",
        "what": "Share count, cash, cash flow, revenue and debt of tracked companies, plus filings with their 8-K items.",
        "why": "Used to calculate dilution, cash runway and most of the risk flags.",
        "terms": [("10k", "10-K and 10-Q"), ("dilution", "Dilution"), ("burn-rate", "Cash burn")],
    },
    "text-flags": {
        "title": "Text search: risk mentions",
        "source": "SEC EDGAR full-text search",
        "what": "Filings that mention going concern, an ATM offering or a reverse split.",
        "why": "These warnings are only visible in the text of filings, not in the financial figures.",
        "terms": [("going-concern", "Going concern"), ("atm", "ATM offering"), ("reverse-split", "Reverse split")],
    },
    "metrics": {
        "title": "Metrics and risk flags",
        "source": "Calculated by Pennystock Tool from collected data",
        "what": "Dilution, cash runway, market cap and risk flags for every tracked company.",
        "why": "The basis for the rejection checks: companies with danger flags are dropped before signals.",
        "terms": [("dilution", "Dilution"), ("market-cap", "Market cap")],
    },
    "signals": {
        "title": "Tenbagger Screen and new signals",
        "source": "Pennystock Tool: Tenbagger Screen (frozen rules, docs/RULES.md)",
        "what": "Every morning evaluates all companies under $5 against the Tenbagger Screen and creates new signals.",
        "why": "Produces the signal notifications, the Signals page and the Screen today list.",
        "terms": [("tenbagger-screen", "Tenbagger Screen"), ("pb", "P/B"), ("fcf", "Free cash flow")],
    },
    "signals-track": {
        "title": "Signal tracking",
        "source": "Pennystock Tool: rule E5",
        "what": "Updates open signals: sell levels, risk warnings and comparison with penny stocks and IWM.",
        "why": "Produces the sell notifications and the return figures on the Signals page.",
        "terms": [("market-regime", "Market regime")],
    },
    "quality": {
        "title": "Data quality",
        "source": "Pennystock Tool: self-check",
        "what": "Checks that price data is fresh and intact and whether today's signals show signs of data errors.",
        "why": "Quality report to the system channel: what to check before buying.",
        "terms": [],
    },
    "ownership": {
        "title": "Large owners and planned sales",
        "source": "SEC EDGAR: 13D, 13G and Form 144",
        "what": "Filings of owners above 5% and insiders' notices of planned sales for companies under $5 and for signal and watchlist companies.",
        "why": "The Large owners section of the company page. Extra information, does not affect signals.",
        "terms": [("13d", "13D"), ("13g", "13G"), ("form144", "Form 144")],
    },
    "shorts": {
        "title": "Short interest",
        "source": "FINRA (free, no key)",
        "what": "Number of shares sold short and days to cover, twice a month.",
        "why": "The Short interest section of the company page. Extra information, does not affect signals.",
        "terms": [("short-interest", "Short interest"), ("days-to-cover", "Days to cover")],
    },
    "customers": {
        "title": "Customer concentration",
        "source": "SEC EDGAR: latest 10-K or 20-F",
        "what": "Finds sentences in the annual report that state a customer's share of sales.",
        "why": "The Customer concentration section of the company page for open signals, the watchlist and screened companies.",
        "terms": [("customer-concentration", "Customer concentration")],
    },
    "mood": {
        "title": "Fear & greed",
        "source": "Own price data (whole US market, SPY, HYG, IEF, TLT) and Form 4 insider buys",
        "what": "Seven gauges are scored against their own two-year history and combined into an index of 0-100.",
        "why": "The Fear & greed page and the sidebar meter. Extra information, does not affect signals.",
        "terms": [("fear-greed", "Fear & greed index")],
    },
    "warrants": {
        "title": "Dilution: warrants, convertibles and ATM",
        "source": "SEC EDGAR: latest 10-K/10-Q and financial data (companyfacts)",
        "what": "Number and exercise price of warrants, dangerous terms (price protection, pre-funded, alternative cashless), convertible notes and ATM programs.",
        "why": "The Dilution threat section of the company page and the Research these first list on the home page. Extra information, does not affect signals.",
        "terms": [("warrant", "Warrant"), ("warrant-overhang", "Warrant overhang")],
    },
    "ai": {
        "title": "AI analysis",
        "source": "Google Gemini (free tier) + SEC 10-K/10-Q",
        "what": "Answers 12 questions about the latest annual report in short, plain English. The quote behind each answer is checked against the report.",
        "why": "For open signals only. The AI analysis section of the company page: why the stock may be cheap, debt maturities, dilution risk and more.",
        "terms": [("ai-analysis", "AI analysis")],
    },
    "calendar": {
        "title": "Weekly calendar",
        "source": "Pennystock Tool: estimate from SEC filing history",
        "what": "On Mondays, the report dates of the next two weeks to the signals channel.",
        "why": "See in advance when the figures of your companies will be updated.",
        "terms": [("report-calendar", "Report dates")],
    },
}


def role_label(r) -> str:
    parts = []
    if r["is_officer"]:
        parts.append(r["officer_title"] or "Officer")
    if r["is_director"]:
        parts.append("Director")
    if r["is_ten_pct"]:
        parts.append("10%+ owner")
    return ", ".join(parts) or "Other"


def _sec_url(cik: int, accession: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{accession}-index.htm"


def insider_buys(days: int = 30, limit: int = 300) -> list:
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    with db() as conn:
        rows = conn.execute(
            """
            SELECT t.accession, t.tx_date, t.filed, t.owner_name, t.owner_cik, t.is_director,
                   t.is_officer, t.is_ten_pct, t.officer_title, t.shares, t.price, t.shares_after,
                   t.issuer_cik, s.ticker, s.last_close, s.last_close_date, s.exchange,
                   c.name AS company
            FROM insider_trades t
            JOIN securities s ON s.ticker = (
                SELECT s2.ticker FROM securities s2
                WHERE s2.cik = t.issuer_cik AND s2.active = 1 AND s2.is_common = 1
                ORDER BY length(s2.ticker), s2.ticker LIMIT 1)
            LEFT JOIN companies c ON c.cik = t.issuer_cik
            WHERE t.tx_code = 'P' AND t.tx_date >= ? AND t.price > 0 AND t.shares > 0 AND t.price < 1000 AND t.shares * t.price < 50000000
              AND s.last_close IS NOT NULL AND s.last_close < ?
            ORDER BY t.tx_date DESC, t.shares * t.price DESC
            LIMIT ?
            """,
            (since, config.SCOPE_MAX_PRICE, limit),
        ).fetchall()

    buyers: dict = {}
    for r in rows:
        buyers.setdefault(r["ticker"], set()).add(r["owner_cik"] or r["owner_name"])

    out = []
    for r in rows:
        value = r["shares"] * r["price"]
        change = (r["last_close"] / r["price"] - 1) * 100 if r["price"] else None
        out.append({
            **dict(r),
            "value": value,
            "change_pct": change,
            "role": role_label(r),
            "cluster": len(buyers[r["ticker"]]) >= 2,
            "buyers": len(buyers[r["ticker"]]),
            "sec_url": _sec_url(r["issuer_cik"], r["accession"]),
        })
    return out


def companies_with_buys(buys: list) -> list:
    by_ticker: dict = {}
    for b in buys:
        c = by_ticker.setdefault(b["ticker"], {
            "cik": b["issuer_cik"],
            "ticker": b["ticker"], "company": b["company"], "exchange": b["exchange"],
            "last_close": b["last_close"], "value": 0.0, "buys": 0, "buyers": b["buyers"],
            "cluster": b["cluster"], "latest": b["tx_date"], "avg_price_num": 0.0, "shares": 0.0,
        })
        c["value"] += b["value"]
        c["buys"] += 1
        c["shares"] += b["shares"]
        c["avg_price_num"] += b["value"]
        c["latest"] = max(c["latest"], b["tx_date"])
    result = []
    for c in by_ticker.values():
        avg = c["avg_price_num"] / c["shares"] if c["shares"] else None
        c["avg_price"] = avg
        c["change_pct"] = (c["last_close"] / avg - 1) * 100 if avg else None
        result.append(c)
    result.sort(key=lambda c: (c["cluster"], c["value"]), reverse=True)
    return result


def overview() -> dict:
    with db() as conn:
        in_scope = conn.execute(
            "SELECT COUNT(*) FROM securities WHERE active = 1 AND is_common = 1 "
            "AND last_close IS NOT NULL AND last_close < ?", (config.SCOPE_MAX_PRICE,)).fetchone()[0]
        under_1 = conn.execute(
            "SELECT COUNT(*) FROM securities WHERE active = 1 AND is_common = 1 "
            "AND last_close IS NOT NULL AND last_close < 1").fetchone()[0]
        last_price_day = conn.execute("SELECT MAX(day) FROM price_days WHERE rows > 0").fetchone()[0]
        price_days = conn.execute("SELECT COUNT(*) FROM price_days WHERE rows > 0").fetchone()[0]
        last_sec_day = conn.execute("SELECT MAX(day) FROM index_days WHERE rows > 0").fetchone()[0]
        runs = conn.execute(
            """
            SELECT r.name, r.ok, r.finished FROM collector_runs r
            JOIN (SELECT name, MAX(id) AS id FROM collector_runs GROUP BY name) l ON l.id = r.id
            """
        ).fetchall()
    failing = [r["name"] for r in runs if r["finished"] is not None and not r["ok"]]
    running = [r["name"] for r in runs if r["finished"] is None]
    return {
        "in_scope": in_scope,
        "under_1": under_1,
        "last_price_day": last_price_day,
        "price_days": price_days,
        "last_sec_day": last_sec_day,
        "failing": failing,
        "running": running,
        "has_runs": bool(runs),
    }


# ---------- companies and risk flags ----------

SORTS = {
    "ticker": "ticker ASC",
    "price": "last_close ASC",
    "mcap": "market_cap DESC",
    "dilution": "dilution_pct DESC",
    "runway": "runway_months ASC",
    "flags": "red_flags DESC, yellow_flags DESC",
    "clean": "red_flags ASC, yellow_flags ASC, market_cap DESC",
}


def _decorate(m: dict) -> dict:
    import json
    from .metrics import FLAG_INFO
    flags = []
    for f in json.loads(m.get("flags") or "[]"):
        sev, title, text, anchor = FLAG_INFO.get(f["flag"], ("info", f["flag"], "", ""))
        url = None
        if f.get("accession"):
            url = _sec_url(m["cik"], f["accession"])
        flags.append({**f, "severity": sev, "title": title, "text": text, "anchor": anchor, "url": url})
    order = {"red": 0, "yellow": 1, "info": 2}
    flags.sort(key=lambda f: order.get(f["severity"], 3))
    return {**m, "flag_list": flags}


def companies_list(view: str = "all", sort: str = "clean", page: int = 1, per_page: int = 100) -> dict:
    where = "active = 1 AND last_close IS NOT NULL AND last_close < ?"
    if view == "clean":
        where += " AND red_flags = 0"
    elif view == "red":
        where += " AND red_flags > 0"
    order = SORTS.get(sort, SORTS["clean"])
    with db() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM company_metrics WHERE {where}",
                             (config.SCOPE_MAX_PRICE,)).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM company_metrics WHERE {where} ORDER BY {order} NULLS LAST, ticker LIMIT ? OFFSET ?",
            (config.SCOPE_MAX_PRICE, per_page, (page - 1) * per_page),
        ).fetchall()
        counts = conn.execute(
            "SELECT COUNT(*) AS all_, SUM(red_flags = 0) AS clean, SUM(red_flags > 0) AS red "
            "FROM company_metrics WHERE active = 1 AND last_close IS NOT NULL AND last_close < ?",
            (config.SCOPE_MAX_PRICE,),
        ).fetchone()
    return {
        "rows": [_decorate(dict(r)) for r in rows],
        "total": total,
        "pages": max(1, (total + per_page - 1) // per_page),
        "counts": {"all": counts["all_"] or 0, "clean": counts["clean"] or 0, "red": counts["red"] or 0},
    }


def company_detail(cik: int):
    from .metrics import ITEM_NAMES
    with db() as conn:
        m = conn.execute("SELECT * FROM company_metrics WHERE cik = ?", (cik,)).fetchone()
        info = conn.execute("SELECT * FROM company_info WHERE cik = ?", (cik,)).fetchone()
        if m is None and info is None:
            return None
        filings = conn.execute(
            "SELECT accession, form, filed, report_date, items FROM sub_filings WHERE cik = ? "
            "ORDER BY filed DESC, accession DESC LIMIT 40", (cik,)).fetchall()
        trades = conn.execute(
            "SELECT accession, tx_date, filed, owner_name, owner_cik, is_director, is_officer, is_ten_pct, "
            "officer_title, tx_code, shares, price, shares_after FROM insider_trades "
            "WHERE issuer_cik = ? AND tx_code IN ('P', 'S') ORDER BY tx_date DESC LIMIT 60", (cik,)).fetchall()
    filing_rows = []
    for f in filings:
        items = [i for i in (f["items"] or "").split(",") if i]
        filing_rows.append({
            **dict(f),
            "item_list": [(i, ITEM_NAMES.get(i, "")) for i in items if i != "9.01"],
            "url": _sec_url(cik, f["accession"]),
        })
    trade_rows = []
    for t in trades:
        value = (t["shares"] or 0) * (t["price"] or 0)
        trade_rows.append({**dict(t), "role": role_label(t), "value": value,
                           "url": _sec_url(cik, t["accession"])})
    with db() as conn:
        prof = conn.execute("SELECT * FROM company_profile WHERE cik = ?", (cik,)).fetchone()
    profile = dict(prof) if prof else {}
    info_d = dict(info) if info else {}
    ticker = (m["ticker"] if m else None) or (info_d.get("tickers") or "").split(",")[0] or None

    def safe_url(u):
        u = (u or "").strip()
        if not u:
            return None
        if not u.startswith(("http://", "https://")):
            u = "https://" + u
        return u if " " not in u and "<" not in u and '"' not in u else None

    research = []
    if ticker:
        t = ticker.replace(".", "-")
        research = [
            ("Yahoo Finance", f"https://finance.yahoo.com/quote/{t}"),
            ("TradingView", f"https://www.tradingview.com/symbols/{ticker.replace('.', '')}/"),
            ("Finviz", f"https://finviz.com/quote.ashx?t={t}"),
            ("OpenInsider", f"http://openinsider.com/search?q={ticker}"),
            ("Stocktwits", f"https://stocktwits.com/symbol/{ticker}"),
        ]
    return {
        "m": _decorate(dict(m)) if m else None,
        "info": info_d,
        "profile": profile,
        "website": safe_url(profile.get("homepage") or info_d.get("website")),
        "research": research,
        "ticker": ticker,
        "filings": filing_rows,
        "trades": trade_rows,
        "cik": cik,
        "edgar_url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type=&dateb=&owner=include&count=40",
    }
