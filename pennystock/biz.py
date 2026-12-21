# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Business analysis for the signal page: fiscal-year figures and plain-language observations.

EXTRA INFORMATION, does not affect the signal. Source: the company's 10-K/10-Q reports (SEC XBRL, about 4 years kept).
Observations are tied to what the 25-year QuantConnect studies found about the Tenbagger Screen.

Markers: ✅ positive · ⚠️ take note · ℹ️ information
"""

import datetime as dt
from collections import defaultdict

from . import metrics


def _annual(rows: list) -> dict:
    """Fiscal-year totals: {period end date: value} (duration 350-380 days, latest filing wins)."""
    out = {}
    for s, e, v in metrics._durations(rows):
        if s and e and 350 <= (e - s).days <= 380:
            out[e] = v
    return out


def _instants(rows: list) -> dict:
    out = {}
    for r in sorted(rows, key=lambda r: r["filed"]):
        if r["end"]:
            out[metrics._d(r["end"])] = r["val"]
    return out


def _near(series: dict, day: dt.date, tol: int = 45):
    best = None
    for d, v in series.items():
        gap = abs((d - day).days)
        if gap <= tol and (best is None or gap < best[0]):
            best = (gap, v)
    return best[1] if best else None


def _usd(v) -> str:
    if v is None:
        return "–"
    sign = "−" if v < 0 else ""
    a = abs(v)
    if a >= 1e9:
        txt = f"${a / 1e9:.2f}B"
    elif a >= 1e6:
        txt = f"${a / 1e6:.1f}M"
    elif a >= 1e3:
        txt = f"${a / 1e3:.0f}K"
    else:
        txt = f"${a:.0f}"
    return sign + txt


def _pct(v, digits=0) -> str:
    return "–" if v is None else f"{v * 100:+.{digits}f}%"


def analyze(conn, cik: int) -> dict:
    data = metrics.load_company(conn, cik)
    facts = defaultdict(list)
    for r in data["facts"]:
        facts[r["concept"]].append(r)
    if not facts:
        return {"years": [], "notes": [], "note": "The company has no XBRL financial statement data."}
    rev, gp, ni = _annual(facts["revenue"]), _annual(facts["gross_profit"]), _annual(facts["net_income"])
    ocf, capex = _annual(facts["op_cf"]), _annual(facts["capex"])
    cash, liab, eq = _instants(facts["cash"]), _instants(facts["liabilities"]), _instants(facts["equity"])
    ac, lc = _instants(facts["assets_current"]), _instants(facts["liabilities_current"])
    ltd = _instants(facts["long_term_debt"])
    shares = dict(metrics.share_series(facts.get("shares_bs") or facts.get("shares_dei") or []))
    ends = sorted(set(rev) | set(ocf) | set(ni), reverse=True)[:4]
    years = []
    for e in sorted(ends):
        f_ocf, f_cap = ocf.get(e), capex.get(e)
        fcf = (f_ocf - abs(f_cap)) if f_ocf is not None and f_cap is not None else f_ocf
        years.append({
            "end": e.isoformat(), "label": f"FY {e.year}" if e.month >= 6 else f"FY {e.year - 1}",
            "revenue": rev.get(e), "gross_margin": (gp[e] / rev[e]) if gp.get(e) and rev.get(e) else None,
            "net_income": ni.get(e), "op_cf": f_ocf, "fcf": fcf,
            "cash": _near(cash, e), "liabilities": _near(liab, e), "equity": _near(eq, e),
            "debt": _near(ltd, e), "shares": _near(shares, e, 120),
            "current_ratio": (_near(ac, e) / _near(lc, e)) if _near(ac, e) and _near(lc, e) else None,
        })
    m = metrics.compute_one(conn, cik, dt.date.today(), data=data)
    mcap, fcf_ttm, rev_ttm = m.get("market_cap"), m.get("fcf_ttm"), m.get("revenue_ttm")
    notes = []

    def add(mark, title, text):
        notes.append({"mark": mark, "title": title, "text": text})

    # Revenue
    revs = [y["revenue"] for y in years if y["revenue"]]
    if len(revs) >= 2 and revs[0] > 0:
        n = len(revs) - 1
        cagr = (revs[-1] / revs[0]) ** (1 / n) - 1 if revs[-1] > 0 else None
        if cagr is not None:
            if cagr > 0.37:
                add("⚠️", f"Revenue is growing fast ({_pct(cagr)}/yr)",
                    "In testing, growth above 37% was worse inside the Tenbagger Screen (the hype is often already in the price).")
            elif cagr < -0.10:
                add("ℹ️", f"Revenue is shrinking ({_pct(cagr)}/yr over {n} years)",
                    "Common in the Tenbagger Screen: the market has priced in the decline. What matters is whether cash flow "
                    "stays positive despite it.")
            else:
                add("✅", f"Revenue is stable ({_pct(cagr)}/yr over {n} years)",
                    "No collapse and no hype: a steady business.")
    # Gross margin
    gms = [y["gross_margin"] for y in years if y["gross_margin"] is not None]
    if len(gms) >= 2:
        diff = gms[-1] - gms[0]
        add("ℹ️" if abs(diff) < 0.05 else ("✅" if diff > 0 else "⚠️"),
            f"Gross margin {gms[-1] * 100:.0f}%"
            + (f" ({'up' if diff > 0 else 'down'} {abs(diff) * 100:.0f} pp)" if abs(diff) >= 0.05 else " (stable)"),
            "Shows how much of sales is left before fixed costs. A falling margin can mean price competition.")
    # Free cash flow
    fcfs = [y["fcf"] for y in years if y["fcf"] is not None]
    if fcfs:
        pos = sum(1 for x in fcfs if x > 0)
        add("✅" if pos == len(fcfs) else ("ℹ️" if pos else "⚠️"),
            f"Free cash flow positive in {pos}/{len(fcfs)} fiscal years",
            "The core of the Tenbagger Screen: the company generates cash and does not need share offerings. The steadier, the more reliable.")
    # Earnings quality
    last = years[-1] if years else {}
    if last.get("net_income") is not None and last.get("op_cf") is not None:
        if last["net_income"] < 0 < last["op_cf"]:
            add("ℹ️", "Net loss, but positive cash flow",
                f"Net income {_usd(last['net_income'])}, operating cash flow {_usd(last['op_cf'])}. The gap usually comes from "
                "accounting items (write-downs, depreciation). It does not consume cash, but check the reason in the report.")
        elif last["op_cf"] < 0 < last["net_income"]:
            add("⚠️", "Profitable, but negative cash flow",
                "Earnings are not turning into cash: receivables or inventory are growing. A worse sign than the reverse.")
    # Balance sheet
    if last.get("cash") is not None:
        net = last["cash"] - (last.get("debt") or 0)
        add("✅" if net > 0 else "ℹ️", f"Net cash {_usd(net)}" if net > 0 else f"Net debt {_usd(-net)}",
            f"Cash {_usd(last['cash'])}, long-term debt {_usd(last.get('debt') or 0)}."
            + (" In testing, indebted recovery names surprisingly did better, but check the maturities."
               if net <= 0 else " There is more cash than long-term debt."))
    if last.get("current_ratio") is not None:
        cr = last["current_ratio"]
        add("ℹ️", f"Liquidity (current ratio) {cr:.1f}",
            "Current assets / current liabilities. Below 1 means short-term liabilities exceed short-term assets; "
            "in testing, however, weaker liquidity did not hurt the Tenbagger Screen.")
    # Share count
    sh = [y["shares"] for y in years if y["shares"]]
    if len(sh) >= 2 and sh[0] > 0:
        chg = sh[-1] / sh[0] - 1
        if chg <= -0.02:
            add("✅", f"Share count down {_pct(chg)} ({len(sh)} years)", "Buybacks: each owner's stake grows.")
        elif chg > 0.10:
            add("⚠️", f"Share count up {_pct(chg)} ({len(sh)} years)",
                "Dilution: in testing, annual dilution above 10% hurt results in every period.")
        else:
            add("✅", f"Share count stable ({_pct(chg)})", "No meaningful dilution.")
    # Valuation
    val = []
    if mcap and rev_ttm and rev_ttm > 0:
        val.append(f"P/S {mcap / rev_ttm:.2f}")
    if mcap and fcf_ttm and fcf_ttm > 0:
        val.append(f"P/FCF {mcap / fcf_ttm:.1f}")
        if last.get("cash") is not None:
            ev = mcap + (last.get("debt") or 0) - last["cash"]
            val.append(f"EV/FCF {ev / fcf_ttm:.1f}")
    if m.get("pb"):
        val.append(f"P/B {m['pb']:.2f}")
    if val:
        add("ℹ️", "Valuation now: " + " · ".join(val),
            "P/FCF 5 means that at the current cash flow the company \"pays for itself\" in five years. "
            "P/B below 0.5 is the best extra condition in testing (Top).")
    keep = ("pb", "market_cap", "net_income_ttm", "op_cf_ttm", "liabilities", "equity", "fcf_ttm", "assets",
            "assets_current", "liabilities_current", "retained_earnings", "ebit_ttm", "last_close")
    return {"years": years, "notes": notes, "note": None, "metrics": {k: m.get(k) for k in keep},
            "ttm": {"revenue": rev_ttm, "fcf": fcf_ttm, "net_income": m.get("net_income_ttm"),
                    "op_cf": m.get("op_cf_ttm"), "mcap": mcap}}
