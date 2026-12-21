# free signals: https://194-242-56-10.sslip.io/m/gh
"""Bankruptcy risk for the signal page: study 16 (25 years of QuantConnect data, 1,624 Tenbagger Screen signals).

Death = the company was delisted below half of the entry price or the price fell below 10% of it within 24 months.
Extra information, does NOT affect the signal.

Result in short (periods 2000-09 / 2010-20 / 2021-23):
  * Base rate: 4.4 / 1.8 / 7.9% of Tenbagger Screen signals died. The screen itself already removes most of the dying names.
  * WARNING (🔴): liabilities above 80% of assets. The only sign with a higher death rate in ALL periods
    (5.0 / 3.0 / 12.5% vs 4.3 / 1.6 / 7.0%) AND no better return (+43 / +35 / -17% vs +71 / +32 / -1%).
  * RISK PROFILE (🟡): Altman Z'' in the distress zone with a net loss, or price under $1. Died more often
    BUT also rose more. More risk, more return: information, not a reason to skip.
  * Other signs (liquidity, cash, falling revenue, new FCF, small company) did not predict death
    consistently, so they are NOT shown as warnings (no false alarms).
"""

BASE_TEXT = ("In testing, 4.4 / 1.8 / 7.9% of Tenbagger Screen signals died within 2 years (2000–09 / 2010–20 / "
             "2021–23). About one in seven of all sub-$5 stocks crashed more than 90% within 5 years, so the screen "
             "already removes most of the dying companies.")


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def z_double_prime(m: dict):
    """Altman Z'' (1995, non-manufacturers): 6.56·X1 + 3.26·X2 + 6.72·X3 + 1.05·X4.
    X1 = working capital / assets, X2 = retained earnings / assets, X3 = operating income / assets,
    X4 = equity / liabilities. Distress zone below 1.1, safe above 2.6."""
    ta, ca, cl = m.get("assets"), m.get("assets_current"), m.get("liabilities_current")
    re_, ebit, eq, tl = m.get("retained_earnings"), m.get("ebit_ttm"), m.get("equity"), m.get("liabilities")
    if not ta or ta <= 0 or None in (ca, cl, re_, ebit, eq) or not tl or tl <= 0:
        return None
    return 6.56 * (ca - cl) / ta + 3.26 * re_ / ta + 6.72 * ebit / ta + 1.05 * eq / tl


def analyze(m: dict, price) -> dict:
    """Returns {"level": "red"|"yellow"|"green", "label", "signs": [(marker, title, text)], "z", "base"}."""
    m = m or {}
    items = []
    ta, tl = m.get("assets"), m.get("liabilities")
    if ta and ta > 0 and tl is not None and tl / ta > 0.8:
        items.append(("🔴", f"Liabilities {_pct(tl / ta)} of assets",
                      "The only sign that was a clear warning in testing: of these Tenbagger Screen signals, "
                      "5.0 / 3.0 / 12.5% died within 2 years (4.3 / 1.6 / 7.0% without it), and the return was no better "
                      "(E5 median +43 / +35 / −17% vs. +71 / +32 / −1%). Check the debt maturities in the report."))
    z = z_double_prime(m)
    ni = m.get("net_income_ttm")
    if z is not None and z < 1.1 and ni is not None and ni < 0:
        items.append(("🟡", f"Altman Z'' {z:.1f} (distress zone) and a net loss",
                      "In testing 7.1 / 3.1 / 9.7% died within 2 years (4.0 / 1.5 / 7.6% without it), BUT they also rose "
                      "clearly more (E5 median +90 / +74 / +4% vs. +64 / +27 / −2%). More risk, more "
                      "return: information, not a reason to skip."))
    if price is not None and 0 < price < 1:
        items.append(("🟡", "Price under $1",
                      "In testing 7.1 / 2.0 / 15.4% died (4.3 / 1.8 / 7.4% without it), but they rose more in the 2000s and "
                      "2010s. The exchange's $1 minimum price can lead to a reverse split."))
    level = "red" if any(i[0] == "🔴" for i in items) else "yellow" if items else "green"
    label = {"red": "🔴 Elevated bankruptcy risk", "yellow": "🟡 Risk profile: more risk, more return",
             "green": "🟢 No tested warning signs"}[level]
    zone = None
    if z is not None:
        zone = "distress zone" if z < 1.1 else "grey zone" if z < 2.6 else "safe"
    return {"level": level, "label": label, "signs": items, "z": z, "zone": zone, "base": BASE_TEXT}
