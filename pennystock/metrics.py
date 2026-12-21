# free signals: https://194-242-56-10.sslip.io/m/gh
"""Company metrics and risk flags from financial statement data and filings.

Metrics are calculated for today's situation, or for any past day using only
information published by then.
"""

import datetime as dt
import json
import time
from collections import defaultdict

from . import config
from .db import db

OFFERING_FORMS = ("S-1", "S-1/A", "S-3", "S-3/A", "F-1", "F-1/A", "F-3", "F-3/A",
                  "424B1", "424B2", "424B3", "424B4", "424B5", "424B7")
LATE_FORMS = ("NT 10-K", "NT 10-Q", "NT 20-F", "NT 10-K/A", "NT 10-Q/A")
DEREG_FORMS = ("15-12B", "15-12G", "15-15D", "15F-12B", "15F-12G", "15F-15D")
FOREIGN_FORMS = ("20-F", "6-K", "40-F")
PERIODIC = ("10-K", "10-Q", "10-K/A", "10-Q/A", "20-F", "40-F", "10-KT")

# Flag: (severity, title, explanation, Learning Centre anchor)
FLAG_INFO = {
    "dilution": ("red", "Dilution", "Share count has grown more than 25% in a year.", "dilution"),
    "dilution_mild": ("yellow", "Mild dilution", "Share count has grown 10–25% in a year.", "dilution"),
    "offering_recent": ("red", "Recent share offering", "An S-1/S-3/F-1/F-3 or 424B filing within the last 90 days.", "s3"),
    "offering_year": ("yellow", "Share offering within a year", "An S-1/S-3/F-1/F-3 or 424B filing within the last year.", "s3"),
    "unregistered_sale": ("red", "Unregistered share sale", "8-K item 3.02 within the last 90 days.", "8k"),
    # Yellow (does not reject): testing showed that names rejected only because of an ATM mention
    # did better than those that passed, in both the development and the test period (34 + 36 events).
    "atm": ("yellow", "ATM offering", "Mention of continuous share sales into the market within the last year.", "atm"),
    "going_concern": ("red", "Going concern", "The latest quarterly or annual report doubts the company's ability to continue.", "going-concern"),
    # Yellow (does not reject): testing showed that names rejected only because of this did better
    # than those that passed in both periods (55 + 19 events). Dilution and offering flags
    # still reject if running out of money leads to an offering.
    "runway_short": ("yellow", "Running out of cash", "Cash lasts less than 12 months at the current burn rate.", "burn-rate"),
    "no_revenue": ("yellow", "No meaningful revenue", "Revenue under $1M over the last 12 months.", "stock"),
    "late_filing": ("red", "Late report", "NT 10-K or NT 10-Q within the last year.", "10k"),
    "auditor_change": ("yellow", "Auditor changed", "8-K item 4.01 within the last year.", "8k"),
    "reverse_split": ("red", "Reverse split", "Reverse split within the last 2 years.", "reverse-split"),
    "reverse_split_proposal": ("yellow", "Reverse split proposed", "A reverse split was proposed to shareholders within the last year.", "reverse-split"),
    "delisting_notice": ("yellow", "Exchange warning", "8-K item 3.01 within the last year (e.g. price under $1).", "delisting"),
    "deregistered": ("red", "Reporting ended", "Form 15: the company stops reporting to the SEC.", "delisting"),
    "foreign": ("info", "Foreign filer", "Reports on forms 20-F/6-K: insider and financial data is more limited.", "sec-regulator"),
    "no_financials": ("yellow", "No financial data", "No SEC XBRL data was found, so risks cannot be checked from the figures.", "10k"),
    "stale_financials": ("yellow", "Outdated financial data", "The latest financial figure is over 15 months old (e.g. a foreign IFRS filer), so the figures do not describe the present.", "10k"),
}

# Plain-language explanations of SEC forms (filing list on the company page)
FORM_NAMES = {
    "3": "New insider: first ownership filing",
    "4": "Insider trade (buy, sale or award shares)",
    "5": "Insider's annual filing of late-reported trades",
    "144": "An insider plans to sell restricted shares",
    "8-K": "Material event (see items)",
    "6-K": "Foreign company's announcement",
    "10-Q": "Quarterly report",
    "10-K": "Annual report and financial statements",
    "10-KT": "Annual report for a transition period",
    "20-F": "Foreign company's annual report",
    "40-F": "Canadian company's annual report",
    "NT 10-Q": "Notice: quarterly report will be late (warning sign)",
    "NT 10-K": "Notice: annual report will be late (warning sign)",
    "DEF 14A": "Proxy statement: annual meeting and votes",
    "PRE 14A": "Preliminary proxy statement",
    "DEFA14A": "Additional proxy material",
    "SC 13D": "Activist: over 5% ownership, intends to influence the company",
    "SCHEDULE 13D": "Activist: over 5% ownership, intends to influence the company",
    "SC 13G": "Passive investor: over 5% ownership",
    "SCHEDULE 13G": "Passive investor: over 5% ownership",
    "S-1": "Share offering: registration (dilution risk)",
    "S-3": "Shelf registration: ready for offerings (dilution risk)",
    "S-8": "Shares for employee compensation plans",
    "F-1": "Foreign company's share offering (dilution risk)",
    "F-3": "Foreign company's shelf registration (dilution risk)",
    "424B1": "Prospectus: offering takes place", "424B2": "Prospectus: offering takes place",
    "424B3": "Prospectus: shares for sale", "424B4": "Prospectus: offering takes place",
    "424B5": "Prospectus: offering from a shelf registration (dilution)", "424B7": "Prospectus: shares for sale",
    "EFFECT": "SEC declared the registration effective",
    "15-12B": "Company stops SEC reporting", "15-12G": "Company stops SEC reporting",
    "15-15D": "Company stops SEC reporting", "25-NSE": "Stock is removed from the exchange",
    "SC TO-T": "Tender offer for the company's shares", "SC TO-I": "Company buys back its own shares in a tender offer",
    "SC 14D9": "Board's position on a tender offer",
    "CORRESP": "Company's correspondence with the SEC", "UPLOAD": "SEC letter to the company",
    "D": "Shares sold privately (unregistered)",
    "ARS": "Annual report to shareholders",
    "S-4": "Merger or acquisition paid in shares",
    "425": "Merger or acquisition communication",
}


def form_name(form: str) -> str:
    """Explanation of a form; suffix /A = correction or update of an earlier filing."""
    form = (form or "").strip()
    if form in FORM_NAMES:
        return FORM_NAMES[form]
    if form.endswith("/A") and form[:-2] in FORM_NAMES:
        return FORM_NAMES[form[:-2]] + " · amendment"
    return ""


ITEM_NAMES = {
    "1.01": "Material agreement", "1.02": "Agreement terminated", "1.03": "Bankruptcy",
    "2.01": "Acquisition completed", "2.02": "Earnings release", "2.03": "New debt",
    "2.04": "Debt acceleration", "2.05": "Restructuring", "2.06": "Impairment",
    "3.01": "Exchange warning / delisting", "3.02": "Unregistered share sale",
    "3.03": "Shareholder rights changed", "4.01": "Auditor changed",
    "4.02": "Financials cannot be relied on", "5.01": "Change of control", "5.02": "Management change",
    "5.03": "Articles amended", "5.07": "Shareholder vote", "7.01": "Announcement (Reg FD)",
    "8.01": "Other event", "9.01": "Exhibits",
}


def _d(s):
    return dt.date.fromisoformat(s[:10]) if s else None


# ---------- financial statement helpers ----------

def latest_instant(rows):
    """Value on the latest balance sheet date: (value, date). The latest filing wins among values for the same date."""
    best = None
    for r in rows:
        key = (r["end"], r["filed"])
        if best is None or key > best[0]:
            best = (key, r["val"])
    return (best[1], best[0][0]) if best else (None, None)


def _durations(rows):
    best = {}
    for r in rows:
        if not r["start"]:
            continue
        key = (r["start"], r["end"])
        if key not in best or r["filed"] > best[key][0]:
            best[key] = (r["filed"], r["val"])
    return [(_d(s), _d(e), v) for (s, e), (_f, v) in best.items()]


def ttm(rows):
    """Sum of the last 12 months for cash flow and income statement items: (value, period end)."""
    items = _durations(rows)
    if not items:
        return None, None
    length = lambda x: (x[1] - x[0]).days  # noqa: E731
    annual = [x for x in items if 350 <= length(x) <= 380]
    latest_end = max(x[1] for x in items)
    current = max((x for x in items if x[1] == latest_end), key=length)
    if length(current) >= 350:
        return current[2], current[1]
    ann = max(annual, key=lambda x: x[1]) if annual else None
    if ann and ann[1] < current[1]:
        target = current[1] - dt.timedelta(days=365)
        prior = [x for x in items if abs((x[1] - target).days) <= 12 and abs(length(x) - length(current)) <= 20]
        if prior:
            return ann[2] + current[2] - prior[0][2], current[1]
        return ann[2], ann[1]
    if ann:
        return ann[2], ann[1]
    quarters = sorted((x for x in items if 80 <= length(x) <= 100), key=lambda x: x[1])[-4:]
    if len(quarters) == 4 and (quarters[-1][1] - quarters[0][0]).days <= 380:
        return sum(q[2] for q in quarters), quarters[-1][1]
    return None, None


def share_series(rows):
    """Share counts over time: [(date, shares)]. Share classes in the same filing are added together."""
    by_accn = defaultdict(float)
    end_of = {}
    for r in rows:
        key = (r["accn"], r["end"])
        by_accn[key] += r["val"]
        end_of[key] = r["end"]
    per_end = {}
    for (accn, end), total in by_accn.items():
        per_end[end] = total  # same date in several filings: either one will do
    return sorted((_d(e), v) for e, v in per_end.items() if v > 0)


def annual_fcf(data: dict, as_of: str):
    """Free cash flow of the latest published FISCAL YEAR (operating cash flow - capex).
    For reconciliation: the study data (Morningstar) may use the fiscal year instead of 12 months."""
    by = defaultdict(list)
    for r in data.get("facts") or []:
        if r["filed"] <= as_of and r["concept"] in ("op_cf", "capex", "capex_sw"):
            by[r["concept"]].append(r)

    def ann(rows):
        out = {}
        for s, e, v in _durations(rows):
            if s and e and 350 <= (e - s).days <= 380:
                out[e] = v
        return out
    ocf = ann(by["op_cf"])
    if not ocf:
        return None
    end = max(ocf)
    cap, sw = ann(by["capex"]).get(end), ann(by["capex_sw"]).get(end)
    return ocf[end] - abs(cap or 0) - abs(sw or 0)


def wavg_series(rows):
    """Weighted average share count: [(period end, shares)]. The same end date often has both
    a quarterly and a year-to-date figure: the shortest period and latest filing are chosen."""
    best = {}
    for r in rows:
        if not r.get("end") or not r.get("val") or r["val"] <= 0:
            continue
        length = (_d(r["end"]) - _d(r["start"])).days if r.get("start") else 0
        cur = best.get(r["end"])
        if cur is None or length < cur[0] or (length == cur[0] and r["filed"] > cur[1]):
            best[r["end"]] = (length, r["filed"], r["val"])
    return sorted((_d(e), v[2]) for e, v in best.items())


# ---------- main calculation ----------

def load_company(conn, cik: int) -> dict:
    """All raw data of a company at once. compute_one picks only what had been published at the time examined."""
    facts = [dict(r) for r in conn.execute(
        "SELECT concept, tag, start, end, val, filed, accn FROM facts WHERE cik = ?", (cik,))]
    filings = [dict(r) for r in conn.execute(
        "SELECT accession, form, filed, items FROM sub_filings WHERE cik = ? ORDER BY filed DESC, accession DESC", (cik,))]
    text = [dict(r) for r in conn.execute(
        "SELECT flag, accession, filed FROM text_flags WHERE cik = ? ORDER BY filed DESC", (cik,))]
    sec = conn.execute(
        "SELECT s.ticker, s.exchange, s.active, s.last_close, s.last_close_date, c.name "
        "FROM securities s LEFT JOIN companies c ON c.cik = s.cik "
        "WHERE s.cik = ? AND s.is_common = 1 ORDER BY s.active DESC, length(s.ticker), s.ticker LIMIT 1",
        (cik,),
    ).fetchone()
    info = conn.execute("SELECT name, tickers, exchanges FROM company_info WHERE cik = ?", (cik,)).fetchone()
    prof = conn.execute("SELECT shares, shares_date FROM company_profile WHERE cik = ? AND shares > 0",
                        (cik,)).fetchone()
    last_ticker = conn.execute(
        "SELECT issuer_ticker FROM insider_trades WHERE issuer_cik = ? AND issuer_ticker IS NOT NULL "
        "ORDER BY tx_date DESC LIMIT 1", (cik,)).fetchone()
    return {
        "facts": facts, "filings": filings, "text": text,
        "sec": dict(sec) if sec else None, "info": dict(info) if info else None,
        "last_ticker": last_ticker[0] if last_ticker else None,
        "profile_shares": (prof[0], prof[1]) if prof else None,
    }


def fscore(facts: dict):
    """Piotroski F-score from the latest and previous fiscal year: (score, number of items calculated)."""
    def annual(concept):
        out = {}
        for s, e, v in _durations(facts.get(concept, [])):
            if 350 <= (e - s).days <= 380:
                out[e] = v
        return out

    def instants(concept):
        out = {}
        for r in sorted(facts.get(concept, []), key=lambda r: r["filed"]):
            out[_d(r["end"])] = r["val"]
        return out

    ni, cfo, rev, gp = annual("net_income"), annual("op_cf"), annual("revenue"), annual("gross_profit")
    if not ni:
        return None, 0
    e1 = max(ni)
    e0 = next((e for e in sorted(ni, reverse=True) if 340 <= (e1 - e).days <= 390), None)

    def at(series, end):
        if end is None:
            return None
        for k, v in series.items():
            if abs((k - end).days) <= 10:
                return v
        return None

    assets, ltd = instants("assets"), instants("long_term_debt")
    ca, cl = instants("assets_current"), instants("liabilities_current")
    shares = dict(share_series(facts.get("shares_bs") or facts.get("shares_dei") or []))
    a1, a0 = at(assets, e1), at(assets, e0)
    checks = []
    if a1:
        checks.append(ni[e1] / a1 > 0)
    if at(cfo, e1) is not None:
        checks.append(at(cfo, e1) > 0)
        checks.append(at(cfo, e1) > ni[e1])
    if a1 and a0 and e0 in ni:
        checks.append(ni[e1] / a1 > ni[e0] / a0)
    if a1 and a0:
        l1, l0 = at(ltd, e1) or 0.0, at(ltd, e0) or 0.0
        checks.append(l1 / a1 <= l0 / a0)
    c1, c0, d1, d0 = at(ca, e1), at(ca, e0), at(cl, e1), at(cl, e0)
    if c1 and c0 and d1 and d0:
        checks.append(c1 / d1 > c0 / d0)
    s1, s0 = at(shares, e1), at(shares, e0)
    if s1 and s0:
        checks.append(s1 <= s0 * 1.02)
    r1, r0, g1, g0 = at(rev, e1), at(rev, e0), at(gp, e1), at(gp, e0)
    if r1 and r0 and g1 is not None and g0 is not None:
        checks.append(g1 / r1 > g0 / r0)
    if r1 and r0 and a1 and a0:
        checks.append(r1 / a1 > r0 / a0)
    if len(checks) < 5:
        return None, len(checks)
    return sum(1 for c in checks if c), len(checks)


def compute_one(conn, cik: int, today: dt.date, data: dict = None, price: dict = None) -> dict:
    """Metrics and flags on the day `today` using only information published by then.

    data  = result of load_company()
    price = {"close": .., "date": ..} price on the day examined; latest price by default
    """
    data = data or load_company(conn, cik)
    as_of = today.isoformat()
    facts = defaultdict(list)
    for r in data["facts"]:
        if r["filed"] <= as_of:
            facts[r["concept"]].append(r)

    def pick_instant(concept):
        return latest_instant(facts.get(concept, []))

    def pick_ttm(concept):
        rows = facts.get(concept, [])
        if not rows:
            return None, None
        # use the source tag that has the most recent data
        by_tag = defaultdict(list)
        for r in rows:
            by_tag[r["tag"]].append(r)
        best = max(by_tag.values(), key=lambda rs: max(x["end"] for x in rs))
        return ttm(best)

    shares_rows = facts.get("shares_dei") or facts.get("shares_bs") or []
    series = share_series(shares_rows)
    if not series and facts.get("shares_wavg"):
        # Share count reported only per class (A/B shares): use the weighted average of the period
        series = wavg_series(facts["shares_wavg"])
    ps_ = data.get("profile_shares")
    if not series and ps_ and ps_[1] and ps_[1] <= as_of:
        # Last resort: total of all share classes from Massive (only from the fetch date onwards)
        series = [(_d(ps_[1]), float(ps_[0]))]
    shares = shares_date = shares_prev = dilution = None
    split_detected = False
    if series:
        shares_date, shares = series[-1]
        target = shares_date - dt.timedelta(days=365)
        candidates = [x for x in series if abs((x[0] - target).days) <= 75]
        if candidates:
            prev_date, shares_prev = min(candidates, key=lambda x: abs((x[0] - target).days))
            window = [x for x in series if x[0] >= prev_date]
            split_detected = any(b[1] < a[1] * 0.5 for a, b in zip(window, window[1:]))
            if not split_detected and shares_prev:
                dilution = (shares / shares_prev - 1) * 100
        recent = [x for x in series if x[0] >= today - dt.timedelta(days=730)]
        split_detected = split_detected or any(b[1] < a[1] * 0.5 for a, b in zip(recent, recent[1:]))

    cash, cash_date = pick_instant("cash")
    op_cf, _ = pick_ttm("op_cf")
    capex_ppe, _ = pick_ttm("capex")
    capex_sw, _ = pick_ttm("capex_sw")
    # Capex = tangible + capitalized software and intangibles (like Morningstar, whose data
    # the 25-year study used). Reconciliation showed that PP&E alone overstates FCF.
    capex = None if capex_ppe is None and capex_sw is None else abs(capex_ppe or 0) + abs(capex_sw or 0)
    # Free cash flow: operating cash flow - capex. If capex is not reported
    # separately (often very small companies), operating cash flow is used as is.
    fcf = (op_cf - capex) if op_cf is not None and capex is not None else op_cf
    revenue, rev_end = pick_ttm("revenue")
    # Revenue growth: this 12 months vs the 12 months ending a year earlier (only figures published by then)
    revenue_growth = None
    if revenue and rev_end:
        cutoff = (rev_end - dt.timedelta(days=330)).isoformat()
        by_tag_prev = defaultdict(list)
        for r in facts.get("revenue", []):
            if r["end"] <= cutoff:
                by_tag_prev[r["tag"]].append(r)
        if by_tag_prev:
            best_prev = max(by_tag_prev.values(), key=lambda rs: max(x["end"] for x in rs))
            revenue_prev, prev_end = ttm(best_prev)
            if revenue_prev and revenue_prev > 0 and prev_end and 300 <= (rev_end - prev_end).days <= 430:
                revenue_growth = revenue / revenue_prev - 1
    net_income, _ = pick_ttm("net_income")
    assets, _ = pick_instant("assets")
    liabilities, _ = pick_instant("liabilities")
    equity, _ = pick_instant("equity")
    if equity is None:
        equity, _ = pick_instant("equity_nci")   # e.g. an Up-C structure: only equity including minorities is reported
    assets_current, _ = pick_instant("assets_current")
    liabilities_current, _ = pick_instant("liabilities_current")
    retained_earnings, _ = pick_instant("retained_earnings")
    ebit, _ = pick_ttm("op_income")
    if liabilities is None and assets is not None and equity is not None:
        liabilities = assets - equity   # some companies do not report total liabilities separately
    # Graham's net current asset value (NCAV): current assets minus ALL liabilities
    ncav = assets_current - liabilities if assets_current is not None and liabilities is not None else None

    runway = None
    if cash is not None and op_cf is not None and op_cf < 0:
        runway = cash / (-op_cf / 12)

    sec, info = data["sec"], data["info"]
    ticker = sec["ticker"] if sec else ((info["tickers"] or "").split(",")[0] if info and info["tickers"] else None)
    ticker = ticker or data["last_ticker"]
    if price is not None:
        last_close, last_close_date = price.get("close"), price.get("date")
    else:
        last_close = sec["last_close"] if sec else None
        last_close_date = sec["last_close_date"] if sec else None
    market_cap = shares * last_close if shares and last_close else None
    fs, fs_n = fscore(facts)

    # ---------- flags ----------
    flags = []
    d90 = (today - dt.timedelta(days=90)).isoformat()
    d365 = (today - dt.timedelta(days=365)).isoformat()
    d730 = (today - dt.timedelta(days=730)).isoformat()
    filings = [f for f in data["filings"] if d730 <= f["filed"] <= as_of]

    def add(flag, date=None, accession=None):
        flags.append({"flag": flag, "date": date, "accession": accession})

    if dilution is not None:
        if dilution > 25:
            add("dilution", shares_date.isoformat())
        elif dilution > 10:
            add("dilution_mild", shares_date.isoformat())

    off = [f for f in filings if f["form"] in OFFERING_FORMS]
    off90 = [f for f in off if f["filed"] >= d90]
    off365 = [f for f in off if f["filed"] >= d365]
    if off90:
        add("offering_recent", off90[0]["filed"], off90[0]["accession"])
    elif off365:
        add("offering_year", off365[0]["filed"], off365[0]["accession"])

    def with_item(item, since):
        for f in filings:
            if f["form"].startswith("8-K") and f["filed"] >= since and item in (f["items"] or "").split(","):
                return f
        return None

    f = with_item("3.02", d90)
    if f:
        add("unregistered_sale", f["filed"], f["accession"])
    f = with_item("4.01", d365)
    if f:
        add("auditor_change", f["filed"], f["accession"])
    f = with_item("3.01", d365)
    if f:
        add("delisting_notice", f["filed"], f["accession"])

    late = [f for f in filings if f["form"] in LATE_FORMS and f["filed"] >= d365]
    if late:
        add("late_filing", late[0]["filed"], late[0]["accession"])
    dereg = [f for f in filings if f["form"] in DEREG_FORMS]
    if dereg:
        add("deregistered", dereg[0]["filed"], dereg[0]["accession"])
    if any(f["form"] in FOREIGN_FORMS for f in filings):
        add("foreign")

    text = {}
    for r in data["text"]:
        if d730 <= r["filed"] <= as_of:
            text.setdefault(r["flag"], []).append(r)
    latest_periodic = next((f for f in filings if f["form"] in PERIODIC), None)
    if latest_periodic and any(r["accession"] == latest_periodic["accession"] for r in text.get("going_concern", [])):
        add("going_concern", latest_periodic["filed"], latest_periodic["accession"])
    atm = [r for r in text.get("atm", []) if r["filed"] >= d365]
    if atm:
        add("atm", atm[0]["filed"], atm[0]["accession"])
    rs = text.get("reverse_split", [])
    if rs:
        add("reverse_split", rs[0]["filed"], rs[0]["accession"])
    elif split_detected:
        add("reverse_split", shares_date.isoformat() if shares_date else None)
    else:
        prop = [r for r in text.get("reverse_split_proposal", []) if r["filed"] >= d365]
        if prop:
            add("reverse_split_proposal", prop[0]["filed"], prop[0]["accession"])

    if runway is not None and runway < 12:
        add("runway_short", cash_date)
    if revenue is not None and revenue < 1_000_000:
        add("no_revenue")
    if not facts:
        add("no_financials")
    else:
        newest = max(r["filed"] for rows in facts.values() for r in rows)
        if (today - _d(newest)).days > 450:
            add("stale_financials", newest)

    red = sum(1 for f in flags if FLAG_INFO[f["flag"]][0] == "red")
    yellow = sum(1 for f in flags if FLAG_INFO[f["flag"]][0] == "yellow")

    return {
        "cik": cik,
        "ticker": ticker,
        "name": (info["name"] if info and info["name"] else (sec["name"] if sec else None)),
        "exchange": sec["exchange"] if sec else (info["exchanges"] if info else None),
        "active": int(sec["active"]) if sec else 0,
        "last_close": last_close,
        "last_close_date": last_close_date,
        "fscore": fs,
        "fscore_n": fs_n,
        "shares": shares,
        "shares_date": shares_date.isoformat() if shares_date else None,
        "shares_prev": shares_prev,
        "dilution_pct": dilution,
        "market_cap": market_cap,
        "cash": cash,
        "cash_date": cash_date,
        "op_cf_ttm": op_cf,
        "runway_months": runway,
        "revenue_ttm": revenue,
        "net_income_ttm": net_income,
        "assets": assets,
        "liabilities": liabilities,
        "equity": equity,
        "assets_current": assets_current,
        "liabilities_current": liabilities_current,
        "retained_earnings": retained_earnings,
        "ebit_ttm": ebit,
        "ncav": ncav,
        "revenue_growth": revenue_growth,
        "capex_ttm": capex,
        "fcf_ttm": fcf,
        "fcf_has_capex": capex is not None,
        "pb": (market_cap / equity) if market_cap and equity and equity > 0 else None,
        "flags": flags,
        "red_flags": red,
        "yellow_flags": yellow,
    }


COLUMNS = ["cik", "computed_at", "ticker", "name", "exchange", "active", "last_close", "last_close_date",
           "shares", "shares_date", "shares_prev", "dilution_pct", "market_cap", "cash", "cash_date",
           "op_cf_ttm", "runway_months", "revenue_ttm", "net_income_ttm", "assets", "liabilities",
           "equity", "flags", "red_flags", "yellow_flags", "fscore", "fscore_n",
           # Industry comparison (intel.py): stored so the comparison does not recalculate every company
           "pb", "fcf_ttm", "revenue_growth", "ebit_ttm", "assets_current", "liabilities_current"]


def compute():
    from .collectors.companies import tracked_ciks
    today = dt.date.today()
    now = int(time.time())
    with db() as conn:
        ciks = tracked_ciks(conn)
        results = []
        for cik in ciks:
            m = compute_one(conn, cik, today)
            m["computed_at"] = now
            m["flags"] = json.dumps(m["flags"], ensure_ascii=False)
            results.append(tuple(m[c] for c in COLUMNS))
        conn.execute("BEGIN")
        conn.execute("DELETE FROM company_metrics")
        conn.executemany(
            f"INSERT INTO company_metrics ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
            results,
        )
        conn.execute("COMMIT")
        clean = conn.execute(
            "SELECT COUNT(*) FROM company_metrics WHERE active = 1 AND red_flags = 0 AND last_close < ?",
            (config.SCOPE_MAX_PRICE,)).fetchone()[0]
    return len(results), f"{len(results)} companies calculated, {clean} tracked without red flags"
