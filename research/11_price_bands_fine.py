# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 11: the screen dollar by dollar $0-20, and is adding $5-10 worthwhile? (2000-2025)
#
# Part A (PRICE rows): bands under $1, 1-2, 2-3, ... 9-10 and 10-20. For each: K10, TOP (P/B < 0.5) and ALL
#   (liquid stocks of the band, even sample). Exit E5, costs 3%, 2000-09 and 2010-20 followed 5 years,
#   2021-23 24 months.
# Part B (PORTFOLIO rows): $100,000, each buy 10% of remaining cash, E5, broker costs and 1% spread:
#   UNDER5 = all signals under $5, UNDER10 = under $5 + $5-10, V5_10 = $5-10 only,
#   UNDER5_TOP / UNDER10_TOP / V5_10_TOP = the same with Top signals only
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

COST = 0.03
SLIP = 0.01
START_CASH = 100000.0
FRAC = 0.10
MIN_BUY = 200.0
MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12
HORIZON = 60
STEPS = 5
SAMPLE = 40
PERIODS = [("00-09", 2000, 2009, 60), ("10-20", 2010, 2020, 60), ("21-23", 2021, 2023, 24)]
BANDS = [("0-1", 0, 1), ("1-2", 1, 2), ("2-3", 2, 3), ("3-4", 3, 4), ("4-5", 4, 5), ("5-6", 5, 6),
         ("6-7", 6, 7), ("7-8", 7, 8), ("8-9", 8, 9), ("9-10", 9, 10), ("10-20", 10, 20)]
GROUPS = ["K10", "TOP", "ALL"]
PORTFOLIOS = {
    "UNDER5": (0, 5, False), "UNDER10": (0, 10, False), "V5_10": (5, 10, False),
    "UNDER5_TOP": (0, 5, True), "UNDER10_TOP": (0, 10, True), "V5_10_TOP": (5, 10, True),
}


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


def ibkr_fee(value, raw_price, sell):
    if value <= 0:
        return 0.0
    shares = value / raw_price if raw_price and raw_price > 0 else value
    fee = min(max(0.005 * shares, 1.0), 0.01 * value)
    if sell:
        fee += min(0.000166 * shares, 8.30) + 0.0000278 * value
    return fee


class Portfolio:
    def __init__(self, name, lo, hi, top_only):
        self.name, self.lo, self.hi, self.top_only = name, lo, hi, top_only
        self.cash = START_CASH
        self.pos = []
        self.fees = 0.0
        self.buys = 0
        self.yearly = {}
        self.peak = START_CASH
        self.maxdd = 0.0

    def _sell(self, p, shares, px):
        shares = min(shares, p["sh"])
        if shares <= 0:
            return
        value = shares * px * (1 - SLIP)
        fee = ibkr_fee(value, px * p["ratio"], True)
        self.cash += value - fee
        self.fees += fee
        p["sh"] -= shares

    def update(self, price_map, raw):
        keep = []
        for p in self.pos:
            px = price_map.get(p["sym"])
            if px is None:
                self._sell(p, p["sh"], p["last"])
            else:
                p["last"] = px
                if raw.get(p["sym"]):
                    p["ratio"] = raw[p["sym"]] / px
                x = px / p["entry"]
                while p["sh"] > 1e-9 and x >= 2 ** (p["step"] + 1):
                    p["step"] += 1
                    self._sell(p, p["sh"] if p["step"] >= STEPS else p["sh"] * 0.5, 2 ** p["step"] * p["entry"])
            if p["sh"] > 1e-9:
                keep.append(p)
        self.pos = keep

    def equity(self):
        return self.cash + sum(p["sh"] * p["last"] * (1 - SLIP) for p in self.pos)

    def buy(self, sig):
        if not (self.lo <= sig["raw"] < self.hi) or (self.top_only and not sig["top"]):
            return
        size = FRAC * self.cash
        fee = ibkr_fee(size, sig["raw"] * (1 + SLIP), False)
        if size < MIN_BUY or self.cash < size + fee:
            return
        self.cash -= size + fee
        self.fees += fee
        self.buys += 1
        self.pos.append({"sym": sig["sym"], "entry": sig["adj"], "sh": size / (sig["adj"] * (1 + SLIP)),
                         "step": 0, "last": sig["adj"], "ratio": sig["raw"] / sig["adj"]})

    def mark(self, year, first_of_year):
        eq = self.equity()
        self.peak = max(self.peak, eq)
        if self.peak > 0:
            self.maxdd = min(self.maxdd, eq / self.peak - 1)
        if first_of_year:
            self.yearly[year] = eq


class PriceBandsFineStudy(QCAlgorithm):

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
        self.portfolios = [Portfolio(k, *v) for k, v in PORTFOLIOS.items()]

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
        first_of_year = self.month_ is None or self.month_[0] != self.time.year
        self.month_ = key
        self.mi += 1
        fl = list(fundamentals)
        price_map, raw = {}, {}
        for f in fl:
            adj = f.adjusted_price
            if adj and adj > 0:
                price_map[f.symbol] = adj
                raw[f.symbol] = f.price
        self._paths(price_map)
        for sk in self.portfolios:
            sk.update(price_map, raw)
        sigs = []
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
            if (fy > 0 and 0 < pb < 1 and low and (revg is None or revg <= 0.37) and not dil
                    and cap and 0 < cap < 5e8):
                prev = self.used.get(s)
                if prev is None or self.mi - prev >= DEDUPE_MONTHS:
                    self.used[s] = self.mi
                    top = pb < 0.5
                    groups.append("K10")
                    if top:
                        groups.append("TOP")
                    score = 50 + (30 if top else 0) + (10 if fy > 0.25 else 0) + (10 if f.price < 1 else 0)
                    sigs.append({"sym": s, "adj": adj, "raw": f.price, "top": top, "score": score})
            if n % SAMPLE == 0:
                groups.append("ALL")
            if groups:
                e = {"y": self.time.year, "entry": adj, "path": [], "done": False, "band": band, "g": groups}
                self.open.setdefault(s, []).append(e)
                self.everything.append(e)
        sigs.sort(key=lambda x: -x["score"])
        for sk in self.portfolios:
            for sig in sigs:
                sk.buy(sig)
            sk.mark(self.time.year, first_of_year)
        return []

    def on_end_of_algorithm(self):
        def cagr(a, b, years):
            if not a or not b or a <= 0 or b <= 0 or years <= 0:
                return None
            return (b / a) ** (1 / years) - 1

        def pc(x):
            return "-" if x is None else f"{x * 100:+.1f}%"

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
        self.log("PENNYSTOCK PORTFOLIO name | final value, CAGR, 00-09, 10-20, 21-25, max drawdown, buys, costs")
        for sk in self.portfolios:
            end = sk.equity()
            y = sk.yearly
            self.log(f"PENNYSTOCK PORTFOLIO {sk.name} | {end:,.0f}$ | CAGR {pc(cagr(START_CASH, end, 26))} | "
                     f"00-09 {pc(cagr(y.get(2000), y.get(2010), 10))} | 10-20 {pc(cagr(y.get(2010), y.get(2021), 11))} | "
                     f"21-25 {pc(cagr(y.get(2021), end, 5))} | DD {pc(sk.maxdd)} | buys {sk.buys} | costs {sk.fees:,.0f}$")
