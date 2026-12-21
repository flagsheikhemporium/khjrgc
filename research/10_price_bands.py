# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 10: does the Tenbagger Screen also work for more expensive stocks? (2000-2025)
#
# The same screen by price band: U1 = under $1, P1_5 = $1-5, P5_10 = $5-10, P10_50 = $10-50, P50 = over $50
# Rows:
#   K10     = screen with market cap under $500M
#   K10_BIG = screen without the market cap limit
#   TOP     = K10 and P/B below 0.5
#   ALL     = all liquid stocks of the same band (benchmark)
# Exit: rule E5. Costs 3%. 2000-09 and 2010-20 followed 5 years, 2021-23 24 months. The ALL group is an even
# sample (every 40th stock per month) to keep the run fast.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

COST = 0.03
MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12
HORIZON = 60
STEPS = 5
SAMPLE = 40
PERIODS = [("00-09", 2000, 2009, 60), ("10-20", 2010, 2020, 60), ("21-23", 2021, 2023, 24)]
BANDS = [("U1", 0, 1), ("P1_5", 1, 5), ("P5_10", 5, 10), ("P10_50", 10, 50), ("P50", 50, 1e9)]
GROUPS = ["K10", "K10_BIG", "TOP", "ALL"]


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


def band_of(price):
    for name, lo, hi in BANDS:
        if lo <= price < hi:
            return name
    return None


class PriceBandsStudy(QCAlgorithm):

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

    def _add(self, s, adj, band, groups):
        e = {"y": self.time.year, "entry": adj, "path": [], "done": False, "band": band, "g": groups}
        self.open.setdefault(s, []).append(e)
        self.everything.append(e)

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
        n = 0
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
            if not (f.price and f.price > 0 and f.dollar_volume > MIN_DOLLAR_VOL and f.has_fundamental_data):
                continue
            band = band_of(f.price)
            if band is None:
                continue
            n += 1
            groups = []
            fy = _val(lambda: f.valuation_ratios.fcf_yield) or 0
            pb = _val(lambda: f.valuation_ratios.pb_ratio) or 0
            low = len(h) >= 6 and adj <= 1.25 * min(h)
            revg = _val(lambda: f.operation_ratios.revenue_growth.one_year)
            dil = len(sh) >= 13 and sh[0] and sh[-1] and sh[-1] / sh[0] - 1 > 0.10
            base = fy > 0 and 0 < pb < 1 and low and (revg is None or revg <= 0.37) and not dil and cap and cap > 0
            if base:
                prev = self.used.get(s)
                if prev is None or self.mi - prev >= DEDUPE_MONTHS:
                    self.used[s] = self.mi
                    groups.append("K10_BIG")
                    if cap < 5e8:
                        groups.append("K10")
                        if pb < 0.5:
                            groups.append("TOP")
            if n % SAMPLE == 0:
                groups.append("ALL")
            if groups:
                self._add(s, adj, band, groups)
        return []

    def on_end_of_algorithm(self):
        self.log("PENNYSTOCK PRICE group band | period: n, E5 median, E5 average, winners %, 10x moves %")
        for g in GROUPS:
            for band, _lo, _hi in BANDS:
                cells = []
                for name, y0, y1, H in PERIODS:
                    sel = [e for e in self.everything if e["band"] == band and g in e["g"] and y0 <= e["y"] <= y1
                           and (e["done"] or len(e["path"]) >= H)]
                    if len(sel) < 10:
                        cells.append(f"{name}: {len(sel)}")
                        continue
                    rets = [e5_value(e["path"], H) * (1 - COST) - 1 for e in sel]
                    ten = sum(1 for e in sel if e["path"] and max(e["path"][:H]) >= 10) / len(sel)
                    cells.append(f"{name}: {len(sel)} {statistics.median(rets) * 100:+.0f}% "
                                f"ka{statistics.fmean(rets) * 100:+.0f}% {sum(1 for r in rets if r > 0) / len(rets) * 100:.0f}% "
                                f"10x {ten * 100:.1f}%")
                self.log(f"PENNYSTOCK PRICE {g} {band} | " + " | ".join(cells))
        for band, lo, hi in BANDS:
            self.log(f"PENNYSTOCK key {band}: price {lo:g}-{hi:g} $" if hi < 1e8 else f"PENNYSTOCK key {band}: over {lo:g} $")
