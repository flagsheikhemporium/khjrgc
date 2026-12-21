# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 05: extra conditions inside the Tenbagger Screen (2000-2025)
#
# Study 04 gave three new observations, now tested INSIDE the screen:
#   1. Very fast revenue growth (> 37%/yr) was the worst quintile in all three periods.
#   2. ROE >= 0 (profitable) had the best medians in the 2010s and 2020s.
#   3. The best vintages were bought after crashes (2002-03, 2008-09, 2020). The penny market's
#      12-month change at entry is tested: crash / neutral / rise.
# All periods are measured by the 24-month result so that 2021-2023 is comparable.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

GROUPS = {
    "K10": "Tenbagger Screen (benchmark)",
    "TOP": "Tenbagger Screen + P/B < 0.5 (Top)",
    "REV_OK": "Tenbagger Screen + revenue growth at most 37%",
    "REV_HI": "Tenbagger Screen + revenue growth over 37%",
    "ROE_POS": "Tenbagger Screen + ROE >= 0",
    "ROE_NEG": "Tenbagger Screen + ROE < 0",
    "MKT_CRASH": "Tenbagger Screen, penny market down over 25% in 12 mo",
    "MKT_MID": "Tenbagger Screen, penny market -25%...0%",
    "MKT_UP": "Tenbagger Screen, penny market up over 12 mo",
    "TOP_REV": "Top + revenue growth at most 37%",
    "TOP_ROE": "Top + ROE >= 0",
}
HORIZON = 60
COST = 0.03
MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12
PERIODS = [("00-09", 2000, 2009), ("10-20", 2010, 2020), ("21-23", 2021, 2023)]


def _val(fn):
    try:
        v = fn()
        if v is None or v != v:
            return None
        return float(v)
    except Exception:
        return None


class ExtraConditionsStudy(QCAlgorithm):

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
        self.open = {}
        self.everything = []
        self.used = {}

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
        self._update(price_map)
        # Penny market state: median 12-month change of liquid sub-$5 stocks (past data only)
        changes = []
        for f in fl:
            h = self.hist.get(f.symbol)
            adj = price_map.get(f.symbol)
            if h and len(h) >= 12 and adj and 0 < f.price < 5 and f.dollar_volume > MIN_DOLLAR_VOL:
                changes.append(adj / h[0] - 1)
        market = statistics.median(changes) if len(changes) >= 100 else None
        mkt = None if market is None else ("MKT_CRASH" if market <= -0.25 else "MKT_UP" if market > 0 else "MKT_MID")
        for f in fl:
            s = f.symbol
            adj = price_map.get(s)
            if adj is None:
                continue
            h = self.hist.get(s)
            if h is None:
                h = self.hist[s] = deque(maxlen=12)
            h.append(adj)
            if not (0 < f.price < 5 and f.dollar_volume > MIN_DOLLAR_VOL and f.has_fundamental_data):
                continue
            fy = _val(lambda: f.valuation_ratios.fcf_yield) or 0
            pb = _val(lambda: f.valuation_ratios.pb_ratio) or 0
            cap = _val(lambda: f.market_cap) or 0
            low = len(h) >= 6 and adj <= 1.25 * min(h)
            if not (fy > 0 and 0 < pb < 1 and low and 0 < cap < 5e8):
                continue
            revg = _val(lambda: f.operation_ratios.revenue_growth.one_year)
            roe = _val(lambda: f.operation_ratios.roe.one_year)
            top = pb < 0.5
            rev_ok = revg is None or revg <= 0.37
            groups = ["K10"]
            if top:
                groups.append("TOP")
                if rev_ok:
                    groups.append("TOP_REV")
                if roe is not None and roe >= 0:
                    groups.append("TOP_ROE")
            groups.append("REV_OK" if rev_ok else "REV_HI")
            if roe is not None:
                groups.append("ROE_POS" if roe >= 0 else "ROE_NEG")
            if mkt:
                groups.append(mkt)
            for g in groups:
                prev = self.used.get((g, s))
                if prev is not None and self.mi - prev < DEDUPE_MONTHS:
                    continue
                self.used[(g, s)] = self.mi
                e = {"g": g, "y": self.time.year, "entry": adj, "m": 0, "max24": 1.0, "last": 1.0,
                     "r24": None, "e24": None, "r60": None, "rem": 1.0, "real": 0.0, "next": 2.0}
                self.open.setdefault(s, []).append(e)
                self.everything.append(e)
        return []

    def _update(self, price_map):
        gone_list = []
        for s, items in self.open.items():
            p = price_map.get(s)
            remaining = []
            for e in items:
                if p is None:
                    self._lopeta(e)
                    continue
                e["m"] += 1
                mult = p / e["entry"]
                e["last"] = mult
                if e["m"] <= 24:
                    e["max24"] = max(e["max24"], mult)
                while e["rem"] > 0 and mult >= e["next"]:
                    sold = e["rem"] * 0.5
                    e["real"] += sold * e["next"]
                    e["rem"] -= sold
                    e["next"] *= 2.0
                if e["m"] == 24:
                    e["r24"] = mult
                    e["e24"] = e["real"] + e["rem"] * mult
                if e["m"] >= HORIZON:
                    e["r60"] = mult
                    self._lopeta(e)
                else:
                    remaining.append(e)
            if remaining:
                self.open[s] = remaining
            else:
                gone_list.append(s)
        for s in gone_list:
            del self.open[s]

    def _lopeta(self, e):
        if e["r24"] is None:
            e["r24"] = e["last"]
            e["e24"] = e["real"] + e["rem"] * e["last"]
        if e["r60"] is None:
            e["r60"] = e["last"]

    def on_end_of_algorithm(self):
        def net(x):
            return x * (1 - COST) - 1

        self.log("PENNYSTOCK group | period: n, 3x within 24mo, med 24mo, E 24mo med, med 5y")
        for g, label in GROUPS.items():
            cells = []
            for name, y0, y1 in PERIODS:
                sel = [e for e in self.everything if e["g"] == g and y0 <= e["y"] <= y1 and e["r24"] is not None]
                if len(sel) < 10:
                    cells.append(f"{name}: {len(sel)}")
                    continue
                h3 = sum(1 for e in sel if e["max24"] >= 3) / len(sel)
                m24 = statistics.median(net(e["r24"]) for e in sel)
                e24 = statistics.median(net(e["e24"]) for e in sel)
                txt = f"{name}: {len(sel)} {h3 * 100:.0f}% {m24 * 100:+.0f}% E{e24 * 100:+.0f}%"
                if y1 <= 2020:
                    m60 = statistics.median(net(e["r60"]) for e in sel if e["r60"] is not None)
                    txt += f" 5y{m60 * 100:+.0f}%"
                cells.append(txt)
            self.log(f"PENNYSTOCK {g} | " + " | ".join(cells))
        for g, label in GROUPS.items():
            self.log(f"PENNYSTOCK key {g}: {label}")
