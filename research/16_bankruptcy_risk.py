# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 16: BANKRUPTCY RISK indicator for Tenbagger Screen signals (2000-2025)
#
# Does not predict return but whether the company DIES within 24 months. Death = delisted below half of the entry
# price (bankruptcy, delisting) OR the price fell below 10% of the entry price. Acquisitions (delisted above half
# of the entry price) are not deaths. For each sign: n and share of signals, death rate with and without the sign,
# 24-month E5 median with and without. A good sign = clearly higher death rate in ALL periods, without removing
# winners. Signs (limits from the literature, chosen in advance, NOT tuned):
#   ZPP_DISTRESS  Altman Z'' below 1.1 (distress zone; Altman 1995, non-manufacturers)
#   ZPP_GREY      Z'' 1.1-2.6 (grey zone)
#   LIQUIDITY     current assets < current liabilities (current ratio below 1)
#   DEBT80        liabilities over 80% of assets
#   CASH10        cash under 10% of liabilities
#   LOSS          12-month net income negative
#   REV_DROP      revenue down over 20% in a year
#   NEW_FCF       FCF was negative 12 months earlier (cash flow has just turned positive)
#   SMALL         market cap under $25M
#   UNDER1        price under $1
# Combinations: distress + loss, and at least 3 signs.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12
HORIZON = 24
STEPS = 5
PERIODS = [("00-09", 2000, 2009), ("10-20", 2010, 2020), ("21-23", 2021, 2023)]
FLAGS = ["ZPP_DISTRESS", "ZPP_GREY", "LIQUIDITY", "DEBT80", "CASH10", "LOSS", "REV_DROP", "NEW_FCF",
         "SMALL", "UNDER1", "DISTRESS_AND_LOSS", "MIN3"]


def _val(fn):
    try:
        v = fn()
        if v is None or v != v:
            return None
        return float(v)
    except Exception:
        return None


def e5_value(path, H):
    rem, real, step = 1.0, 0.0, 0
    p = path[:H]
    for x in p:
        while rem > 0 and x >= 2 ** (step + 1):
            step += 1
            sold = rem if step >= STEPS else rem * 0.5
            real += sold * 2 ** step
            rem -= sold
        if rem <= 0:
            return real
    return real + rem * (p[-1] if p else 1.0)


class BankruptcyRiskStudy(QCAlgorithm):

    def initialize(self):
        self.set_start_date(2000, 1, 1)
        self.set_end_date(2025, 12, 31)
        self.set_cash(100000)
        self.add_equity("SPY", Resolution.DAILY)
        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe(self.select)
        self.month_ = None
        self.mi = 0
        self.hist = {}
        self.stocks = {}
        self.fcf_hist = {}
        self.used = {}
        self.open = {}
        self.everything = []

    def _paths(self, price_map):
        gone_list = []
        for s, items in self.open.items():
            p = price_map.get(s)
            remaining = []
            for e in items:
                if p is None:
                    e["done"] = True
                    e["gone"] = True
                    continue
                e["path"].append(p / e["entry"])
                if len(e["path"]) >= HORIZON:
                    e["done"] = True
                else:
                    remaining.append(e)
            if remaining:
                self.open[s] = remaining
            else:
                gone_list.append(s)
        for s in gone_list:
            del self.open[s]

    def select(self, fundamentals):
        key = (self.time.year, self.time.month)
        if key == self.month_:
            return Universe.UNCHANGED
        self.month_ = key
        self.mi += 1
        fl = list(fundamentals)
        price_map = {}
        for f in fl:
            adj = f.adjusted_price
            if adj and adj > 0:
                price_map[f.symbol] = adj
        self._paths(price_map)
        for f in fl:
            s = f.symbol
            adj = price_map.get(s)
            if adj is None:
                continue
            h = self.hist.get(s)
            if h is None:
                h = self.hist[s] = deque(maxlen=12)
            h.append(adj)
            cap = _val(lambda: f.market_cap) if f.has_fundamental_data else None
            sh = self.stocks.get(s)
            if sh is None:
                sh = self.stocks[s] = deque(maxlen=13)
            sh.append(cap / f.price if cap and f.price and f.price > 0 else None)
            if not f.has_fundamental_data:
                continue
            ocf = _val(lambda: f.financial_statements.cash_flow_statement.operating_cash_flow.twelve_months)
            capex = _val(lambda: f.financial_statements.cash_flow_statement.capital_expenditure.twelve_months)
            fcf = (ocf - abs(capex or 0)) if ocf is not None else None
            fh = self.fcf_hist.get(s)
            if fh is None:
                fh = self.fcf_hist[s] = deque(maxlen=13)
            fh.append(fcf)
            if not (0 < f.price < 5 and f.dollar_volume > MIN_DOLLAR_VOL):
                continue
            pb = _val(lambda: f.valuation_ratios.pb_ratio) or 0
            low = len(h) >= 6 and adj <= 1.25 * min(h)
            revg = _val(lambda: f.operation_ratios.revenue_growth.one_year)
            dil = len(sh) >= 13 and sh[0] and sh[-1] and sh[-1] / sh[0] - 1 > 0.10
            if not (0 < pb < 1 and low and cap and 0 < cap < 5e8 and (revg is None or revg <= 0.37) and not dil):
                continue
            if fcf is None or fcf <= 0:
                continue
            prev = self.used.get(s)
            if prev is not None and self.mi - prev < DEDUPE_MONTHS:
                continue
            self.used[s] = self.mi

            bs = f.financial_statements.balance_sheet
            ta = _val(lambda: bs.total_assets.value)
            ca = _val(lambda: bs.current_assets.value)
            cl = _val(lambda: bs.current_liabilities.value)
            tl = _val(lambda: bs.total_liabilities_net_minority_interest.value)
            re_ = _val(lambda: bs.retained_earnings.value)
            eq = _val(lambda: bs.stockholders_equity.value)
            cash = _val(lambda: bs.cash_and_cash_equivalents.value)
            ebit = _val(lambda: f.financial_statements.income_statement.ebit.twelve_months)
            ni = _val(lambda: f.financial_statements.income_statement.net_income.twelve_months)

            flags = set()
            if ta and ta > 0 and ca is not None and cl is not None and re_ is not None and ebit is not None \
                    and eq is not None and tl and tl > 0:
                z = 6.56 * (ca - cl) / ta + 3.26 * re_ / ta + 6.72 * ebit / ta + 1.05 * eq / tl
                if z < 1.1:
                    flags.add("ZPP_DISTRESS")
                elif z < 2.6:
                    flags.add("ZPP_GREY")
            if ca is not None and cl and cl > 0 and ca < cl:
                flags.add("LIQUIDITY")
            if tl is not None and ta and ta > 0 and tl / ta > 0.8:
                flags.add("DEBT80")
            if cash is not None and tl and tl > 0 and cash / tl < 0.10:
                flags.add("CASH10")
            if ni is not None and ni < 0:
                flags.add("LOSS")
            if revg is not None and revg < -0.20:
                flags.add("REV_DROP")
            if len(fh) >= 13 and fh[0] is not None and fh[0] <= 0:
                flags.add("NEW_FCF")
            if cap < 25e6:
                flags.add("SMALL")
            if f.price < 1:
                flags.add("UNDER1")
            if "ZPP_DISTRESS" in flags and "LOSS" in flags:
                flags.add("DISTRESS_AND_LOSS")
            base_flags = {"ZPP_DISTRESS", "LIQUIDITY", "DEBT80", "CASH10", "LOSS", "REV_DROP", "NEW_FCF", "SMALL"}
            if len(flags & base_flags) >= 3:
                flags.add("MIN3")
            e = {"y": self.time.year, "entry": adj, "path": [], "done": False, "gone": False, "flags": flags}
            self.open.setdefault(s, []).append(e)
            self.everything.append(e)
        return []

    def on_end_of_algorithm(self):
        def dead(e):
            p = e["path"][:HORIZON]
            last = p[-1] if p else 1.0
            if e["gone"] and len(p) < HORIZON and last < 0.5:
                return True
            return bool(p) and min(p) <= 0.10

        def stats(sel):
            if not sel:
                return None, None
            d = sum(1 for e in sel if dead(e)) / len(sel) * 100
            r = statistics.median(e5_value(e["path"], HORIZON) * 0.97 - 1 for e in sel) * 100
            return d, r

        done = [e for e in self.everything if e["done"] or len(e["path"]) >= HORIZON]
        cells = []
        for name, y0, y1 in PERIODS:
            sel = [e for e in done if y0 <= e["y"] <= y1]
            d, r = stats(sel)
            cells.append(f"{name}: n {len(sel)} death rate {d:.1f}% E5 {r:+.0f}%" if sel else f"{name}: 0")
        self.log("PENNYSTOCK BANKRUPTCY BASE | " + " | ".join(cells))
        self.log("PENNYSTOCK BANKRUPTCY sign | period: n with sign (share) | death rate with/without | E5 median with/without")
        for fl in FLAGS:
            cells = []
            for name, y0, y1 in PERIODS:
                sel = [e for e in done if y0 <= e["y"] <= y1]
                yes = [e for e in sel if fl in e["flags"]]
                no = [e for e in sel if fl not in e["flags"]]
                if len(yes) < 10 or len(no) < 10:
                    cells.append(f"{name}: n {len(yes)}")
                    continue
                dy, ry = stats(yes)
                dn, rn = stats(no)
                cells.append(f"{name}: n {len(yes)} ({len(yes) / len(sel) * 100:.0f}%) | {dy:.1f}/{dn:.1f}% | {ry:+.0f}/{rn:+.0f}%")
            self.log(f"PENNYSTOCK BANKRUPTCY {fl} | " + " || ".join(cells))
