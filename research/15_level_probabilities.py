# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 15: how often does a signal reach the sell levels 2x, 4x, 8x, 16x and 32x? (2000-2025)
#
# Extra information for the signal page, does not affect the signal. Screen as in Pennystock Tool (FCF from the
# cash flow statement, study 14).
# Groups: TOP (P/B < 0.5), BUY (P/B 0.5-1), UNDER1 (price < $1), P1_5 ($1-5).
# For each level: share of signals that reached it within 12 / 24 / 60 months, and the median time (months) for
# those that reached it within 60 months. Delisted stocks are included (they do not reach it).
# Measured on closes at the start of the month: in reality levels are reached slightly more often.
# Periods 2000-09 and 2010-20 (5 years of follow-up) and 2021-23 (24 months only).
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12
HORIZON = 60
LEVELS = [2, 4, 8, 16, 32]
PERIODS = [("00-09", 2000, 2009, 60), ("10-20", 2010, 2020, 60), ("21-23", 2021, 2023, 24)]
GROUPS = ["TOP", "BUY", "UNDER1", "P1_5"]


def _val(fn):
    try:
        v = fn()
        if v is None or v != v:
            return None
        return float(v)
    except Exception:
        return None


def first_hit(path, level):
    for i, x in enumerate(path):
        if x >= level:
            return i + 1
    return None


class LevelProbabilitiesStudy(QCAlgorithm):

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
            if not (0 < f.price < 5 and f.dollar_volume > MIN_DOLLAR_VOL and f.has_fundamental_data):
                continue
            pb = _val(lambda: f.valuation_ratios.pb_ratio) or 0
            low = len(h) >= 6 and adj <= 1.25 * min(h)
            revg = _val(lambda: f.operation_ratios.revenue_growth.one_year)
            dil = len(sh) >= 13 and sh[0] and sh[-1] and sh[-1] / sh[0] - 1 > 0.10
            if not (0 < pb < 1 and low and cap and 0 < cap < 5e8 and (revg is None or revg <= 0.37) and not dil):
                continue
            ocf = _val(lambda: f.financial_statements.cash_flow_statement.operating_cash_flow.twelve_months)
            capex = _val(lambda: f.financial_statements.cash_flow_statement.capital_expenditure.twelve_months)
            if ocf is None or ocf - abs(capex or 0) <= 0:
                continue
            prev = self.used.get(s)
            if prev is not None and self.mi - prev < DEDUPE_MONTHS:
                continue
            self.used[s] = self.mi
            groups = ["TOP" if pb < 0.5 else "BUY", "UNDER1" if f.price < 1 else "P1_5"]
            e = {"y": self.time.year, "entry": adj, "path": [], "done": False, "g": groups}
            self.open.setdefault(s, []).append(e)
            self.everything.append(e)
        return []

    def on_end_of_algorithm(self):
        self.log("PENNYSTOCK LEVEL group period | n | level: % 12mo / % 24mo / % 60mo / median time mo")
        for g in GROUPS:
            for name, y0, y1, H in PERIODS:
                sel = [e for e in self.everything if g in e["g"] and y0 <= e["y"] <= y1 and (e["done"] or len(e["path"]) >= H)]
                if len(sel) < 10:
                    self.log(f"PENNYSTOCK LEVEL {g} {name} | n {len(sel)}")
                    continue
                cells = []
                for L in LEVELS:
                    hits = [first_hit(e["path"][:H], L) for e in sel]
                    p12 = sum(1 for x in hits if x is not None and x <= 12) / len(sel) * 100
                    p24 = sum(1 for x in hits if x is not None and x <= 24) / len(sel) * 100
                    p60 = sum(1 for x in hits if x is not None) / len(sel) * 100
                    got = [x for x in hits if x is not None]
                    med = f"{statistics.median(got):.0f}" if got else "-"
                    if H < 60:
                        cells.append(f"{L}x {p12:.1f}/{p24:.1f}/-/{med}")
                    else:
                        cells.append(f"{L}x {p12:.1f}/{p24:.1f}/{p60:.1f}/{med}")
                self.log(f"PENNYSTOCK LEVEL {g} {name} | n {len(sel)} | " + " | ".join(cells))
