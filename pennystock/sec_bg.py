# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""SEC background for a signal: what the company's filings tell. EXTRA INFORMATION, does not affect the signal.

Goes through SEC filings and insider trades from the 12 months before the signal (and those after it) and
writes the findings in plain language: what was found, what it means and what to check yourself.

Markers: 🔴 serious, check before doing anything · 🟡 take note · 🟢 positive · ℹ️ information
"""

import datetime as dt

ORDER = {"🔴": 0, "🟡": 1, "🟢": 2, "ℹ️": 3}
MERGER_FORMS = {"425", "DEFM14A", "PREM14A", "DEFM14C", "PREM14C", "SC TO-T", "SC TO-I", "SC 14D9",
                "SC TO-T/A", "SC TO-I/A", "SC 14D9/A", "SC 13E3", "SC 13E3/A"}
OFFER_REG = {"S-1", "S-1/A", "S-3", "S-3/A", "F-1", "F-1/A", "F-3", "F-3/A"}
OFFER_DONE_PREFIX = "424B"


def _url(cik: int, accession: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{accession}-index.htm"


def _date(d: str) -> str:
    try:
        x = dt.date.fromisoformat(d[:10])
        return x.isoformat()
    except (TypeError, ValueError):
        return d or "–"


def _usd(v: float) -> str:
    v = v or 0
    if v >= 1e6:
        return f"${v / 1e6:.1f}M"
    if v >= 1e3:
        return f"${v / 1e3:.0f},000"
    return f"${v:.0f}"


def analyze(conn, cik: int, signal_date: str, metrics: dict = None) -> dict:
    """Returns {"findings": [...], "checklist": [...], "since": date}. Each finding:
    {"mark", "title", "text", "links": [(title, url)], "after": bool}."""
    sd = dt.date.fromisoformat(signal_date[:10])
    since = (sd - dt.timedelta(days=365)).isoformat()
    rows = [dict(r) for r in conn.execute(
        "SELECT accession, form, filed, items FROM sub_filings WHERE cik = ? AND filed >= ? "
        "ORDER BY filed DESC, accession DESC", (cik, since))]
    trades = [dict(r) for r in conn.execute(
        "SELECT tx_code, shares, price, tx_date, accession FROM insider_trades "
        "WHERE issuer_cik = ? AND tx_code IN ('P', 'S') AND tx_date >= ? AND price > 0", (cik, since))]
    findings, checklist = [], []

    def items(f):
        return [i for i in (f.get("items") or "").split(",") if i]

    def with_item(code):
        return [f for f in rows if f["form"].startswith("8-K") and code in items(f)]

    def forms(pred):
        return [f for f in rows if pred(f["form"])]

    def add(mark, title, text, fl=None):
        fl = fl or []
        findings.append({
            "mark": mark, "title": title, "text": text,
            "links": [(f"{f['form']} {_date(f['filed'])}", _url(cik, f["accession"])) for f in fl[:3]],
            "after": any(f["filed"][:10] > signal_date[:10] for f in fl),
        })

    # Merger / acquisition
    merger = forms(lambda x: x in MERGER_FORMS)
    ended = with_item("1.02")
    if merger and ended and ended[0]["filed"] >= merger[-1]["filed"]:
        add("🔴", "A merger appears to have been cancelled",
            f"The company had a merger or acquisition pending ({len(merger)} filings, e.g. form 425), followed "
            f"by an 8-K with item 1.02 (a material agreement ended). If the price was based on the deal price, "
            f"this may explain the collapse. Read the 1.02 filing: which agreement ended and why.", ended + merger)
        checklist.append(("Read the 8-K " + _date(ended[0]["filed"]) + " (1.02): which agreement ended?",
                          _url(cik, ended[0]["accession"])))
    elif merger:
        add("🟡", "Merger or acquisition pending",
            f"{len(merger)} deal-related filings (e.g. 425, a merger proxy statement or a "
            f"tender offer). The price often follows the deal price, which can limit the upside.", merger)
    elif ended:
        add("🟡", "A material agreement ended",
            f"8-K item 1.02 ({len(ended)} filings). Could be an important customer, loan or partnership agreement.",
            ended)

    # Serious 8-K items
    serious = [
        ("1.03", "🔴", "Bankruptcy or reorganization", "The company has filed for bankruptcy or reorganization (Chapter 7/11). "
                                                  "Shareholders are often left with nothing."),
        ("2.04", "🔴", "Debt acceleration triggered",
         "Creditors may demand immediate repayment (e.g. a covenant breach). Check whether negotiations are under way."),
        ("3.01", "🔴", "Exchange warning or delisting",
         "The company does not meet exchange requirements (e.g. price under $1 or a late report). A "
         "reverse split or a move to the OTC market may follow."),
        ("4.02", "🔴", "Financial statements cannot be relied on",
         "Earlier financial statements will be restated. The figures behind the Tenbagger Screen may be wrong."),
        ("4.01", "🟡", "Auditor changed",
         "Can be routine, but sometimes a sign of disagreement. Read whether the auditor resigned."),
        ("5.01", "🟡", "Change of control", "The company has a new main owner."),
        ("2.06", "🟡", "Impairment (write-down)",
         "An accounting loss, e.g. on goodwill. Usually consumes no cash, but tells that some "
         "business is now valued lower than before."),
        ("2.05", "🟡", "Restructuring", "Layoffs or closing of operations. One-off costs ahead."),
        ("2.03", "🟡", "New debt", "The company has taken on new debt or financing. Check the terms and interest rate."),
    ]
    for code, mark, title, text in serious:
        hit = with_item(code)
        if hit:
            add(mark, title + (f" ({len(hit)} times)" if len(hit) > 1 else ""), text, hit)

    # Late reports
    late = forms(lambda x: x.startswith("NT 10"))
    if late:
        add("🔴", "Late report", "The company announced it cannot file its quarterly or annual report on time "
                                      "(NT 10-Q/NT 10-K). Often a sign of accounting or financing problems.", late)

    # Share offering
    done = forms(lambda x: x.startswith(OFFER_DONE_PREFIX))
    reg = forms(lambda x: x in OFFER_REG)
    if done:
        add("🔴", "Share offering completed",
            f"Form 424B ({len(done)} filings): the company has sold new shares, which dilutes current owners.", done)
    elif reg:
        add("🟡", "Share offering being prepared",
            "A registration (S-1/S-3) lets the company sell new shares at any time.", reg)

    # Management and insiders
    mgmt = with_item("5.02")
    if len(mgmt) >= 3:
        add("🟡", f"Frequent management changes ({len(mgmt)} changes)",
            "8-K item 5.02 repeats: executives or directors have left and joined. Could be a new direction "
            "(good or bad) or an internal crisis. Read the latest: who left and why.", mgmt)
        checklist.append(("Read the latest management change 8-K " + _date(mgmt[0]["filed"]) + ": who left, who joined?",
                          _url(cik, mgmt[0]["accession"])))
    elif mgmt:
        add("ℹ️", "Management change", f"8-K item 5.02 ({len(mgmt)} filings).", mgmt)
    new_ins = forms(lambda x: x == "3")
    if len(new_ins) >= 3:
        add("ℹ️", f"New insiders: {len(new_ins)}",
            "Form 3 = the first ownership filing of a new executive or director. Several at once "
            "points to new management or a new board.", new_ins)
    plan = forms(lambda x: x == "144")
    buys = [t for t in trades if t["tx_code"] == "P"]
    sells = [t for t in trades if t["tx_code"] == "S"]
    bval = sum((t["shares"] or 0) * (t["price"] or 0) for t in buys)
    sval = sum((t["shares"] or 0) * (t["price"] or 0) for t in sells)
    if buys:
        add("🟢", f"Insiders bought {_usd(bval)} on the open market",
            f"{len(buys)} buys in 12 months. Management is putting its own money into the company."
            + (f" Sales over the same period {_usd(sval)}." if sells else ""))
    elif sells:
        add("🟡", f"Insiders sold {_usd(sval)}, no buys",
            f"{len(sells)} open-market sales in 12 months and not a single buy. Selling can be routine (taxes, "
            "options), but a lack of buying while the price collapses is not a good sign.")
    if plan:
        add("🟡", f"An insider plans to sell ({len(plan)} filings)",
            "Form 144 = notice of intent to sell restricted shares soon. Can weigh on the price.", plan)

    # Owners
    act = forms(lambda x: x.startswith("SC 13D") or x.startswith("SCHEDULE 13D"))
    if act:
        add("🟢", "Activist investor (13D)",
            "An investor owns over 5% and intends to influence the company (e.g. a sale, new management, dividends).", act)
    pas = forms(lambda x: x.startswith("SC 13G") or x.startswith("SCHEDULE 13G"))
    if pas and not act:
        add("ℹ️", "Large passive owner (13G)", "A fund or investor owns over 5% with no intention to influence.", pas)
    rights = with_item("3.03") + with_item("5.03")
    if rights:
        add("ℹ️", "Articles or shareholder rights changed",
            "8-K item 3.03/5.03. Often a reverse split, an increase in authorized shares or another charter change.", rights)

    # Financial figures (snapshot at signal time)
    m = metrics or {}
    ni, ocf = m.get("net_income_ttm"), m.get("op_cf_ttm")
    if ni is not None and ocf is not None and ni < 0 < ocf:
        add("ℹ️", "Net loss, but cash flow is positive",
            f"Net loss {_usd(abs(ni))}, operating cash flow +{_usd(ocf)}. The loss probably comes from "
            "accounting items (write-downs, depreciation). Verify in the latest report.")
    liab, eq = m.get("liabilities"), m.get("equity")
    if liab and eq and eq > 0 and liab / eq > 3:
        add("🟡", f"A lot of debt (liabilities {liab / eq:.1f}× equity)",
            "In testing, indebted recovery names surprisingly did well, but check the debt maturities: "
            "if a large loan matures soon, the company may be forced into a share offering.")

    # Reports to read
    rep = forms(lambda x: x in ("10-Q", "10-K", "10-Q/A", "10-K/A"))
    if rep:
        checklist.append((f"Read the latest {rep[0]['form']} ({_date(rep[0]['filed'])}): look for \"going concern\", "
                          "\"substantial doubt\", debt maturities and write-downs", _url(cik, rep[0]["accession"])))
    earn = with_item("2.02")
    if earn:
        checklist.append((f"Read the latest earnings release 8-K {_date(earn[0]['filed'])}: how does management explain the result?",
                          _url(cik, earn[0]["accession"])))
    findings.sort(key=lambda f: ORDER.get(f["mark"], 9))
    counts = {k: sum(1 for f in findings if f["mark"] == k) for k in ORDER}
    return {"findings": findings, "checklist": checklist, "since": since, "counts": counts}


def filing_lines(res: dict, limit: int = 5) -> str:
    """Short summary for the notification card: the main findings on their own lines."""
    out = [f"{f['mark']} {f['title']}" for f in res["findings"] if f["mark"] != "ℹ️"][:limit]
    return "\n".join(out) if out else "🟢 Nothing to note in 12 months of filings."
