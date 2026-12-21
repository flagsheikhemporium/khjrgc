# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 03: refining the Tenbagger Screen (2000-2025)
#
# Question: when a company is already in the screen (FCF > 0, P/B < 1, near the 12-month low, market cap
# < $500M), which EXTRA condition improves the result? Every subgroup was chosen in advance. A reliable
# improvement shows in both 2000-2009 and 2010-2020. A difference in only one decade is chance.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

GROUPS = {
    "K10": "Tenbagger Screen (benchmark)",
    "NOFIN": "No financials or real estate",
    "FIN": "Financials and real estate only",
    "FCF_LO": "FCF yield under 10%",
    "FCF_MID": "FCF yield 10-25%",
    "FCF_HI": "FCF yield over 25%",
    "PB_LO": "P/B below 0.5",
    "PB_HI": "P/B 0,5-1",
    "CAP_S": "Market cap under $50M",
    "CAP_M": "Market cap $50-200M",
    "CAP_L": "Market cap $200-500M",
    "U1": "Price under $1",
    "P15": "Price $1-5",
    "MOM": "Price up over 6 months",
    "NOMOM": "Price down over 6 months",
}
HORIZON = 60
COST = 0.03
MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12
PERIODS = [("2000-2009", 2000, 2009), ("2010-2020", 2010, 2020), ("2000-2020", 2000, 2020)]
FIN_SECTORS = (MorningstarSectorCode.FINANCIAL_SERVICES, MorningstarSectorCode.REAL_ESTATE)


class ScreenRefinementStudy(QCAlgorithm):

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
        self.done = []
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
            fy = f.valuation_ratios.fcf_yield or 0
            pb = f.valuation_ratios.pb_ratio or 0
            cap = f.market_cap or 0
            low = len(h) >= 6 and adj <= 1.25 * min(h)
            if not (fy > 0 and 0 < pb < 1 and low and 0 < cap < 5e8):
                continue
            groups = ["K10"]
            fin = f.asset_classification.morningstar_sector_code in FIN_SECTORS
            groups.append("FIN" if fin else "NOFIN")
            groups.append("FCF_LO" if fy < 0.10 else "FCF_MID" if fy <= 0.25 else "FCF_HI")
            groups.append("PB_LO" if pb < 0.5 else "PB_HI")
            groups.append("CAP_S" if cap < 5e7 else "CAP_M" if cap < 2e8 else "CAP_L")
            groups.append("U1" if f.price < 1 else "P15")
            if len(h) >= 7:
                groups.append("MOM" if adj > h[-7] else "NOMOM")
            for g in groups:
                prev = self.used.get((g, s))
                if prev is not None and self.mi - prev < DEDUPE_MONTHS:
                    continue
                self.used[(g, s)] = self.mi
                self.open.setdefault(s, []).append({
                    "g": g, "y": self.time.year, "t": s.value, "entry": adj, "m": 0,
                    "max": 1.0, "last": 1.0, "r12": None, "r36": None,
                    "rem": 1.0, "real": 0.0, "next": 2.0,
                })
        return []

    def _update(self, price_map):
        gone_list = []
        for s, items in self.open.items():
            p = price_map.get(s)
            remaining = []
            for e in items:
                if p is None:
                    self._valmis(e)
                    continue
                e["m"] += 1
                mult = p / e["entry"]
                e["last"] = mult
                e["max"] = max(e["max"], mult)
                while e["rem"] > 0 and mult >= e["next"]:
                    sold = e["rem"] * 0.5
                    e["real"] += sold * e["next"]
                    e["rem"] -= sold
                    e["next"] *= 2.0
                if e["m"] == 12:
                    e["r12"] = mult
                if e["m"] == 36:
                    e["r36"] = mult
                if e["m"] >= HORIZON:
                    self._valmis(e)
                else:
                    remaining.append(e)
            if remaining:
                self.open[s] = remaining
            else:
                gone_list.append(s)
        for s in gone_list:
            del self.open[s]

    def _valmis(self, e):
        if e["r12"] is None:
            e["r12"] = e["last"]
        if e["r36"] is None:
            e["r36"] = e["last"]
        e["evalue"] = e["real"] + e["rem"] * e["last"]
        self.done.append(e)

    def on_end_of_algorithm(self):
        def net(x):
            return x * (1 - COST) - 1

        def pct(x):
            return f"{x * 100:+.0f}%"

        self.log("PENNYSTOCK group | period | n | 3x | 5x | 10x | crashed >90% | med 12mo | med 5y | E med | E avg")
        for g in GROUPS:
            for name, y0, y1 in PERIODS:
                sel = [e for e in self.done if e["g"] == g and y0 <= e["y"] <= y1]
                n = len(sel)
                if n < 10:
                    self.log(f"PENNYSTOCK {g} | {name} | {n} | too few")
                    continue
                hit3 = sum(1 for e in sel if e["max"] >= 3) / n
                hit5 = sum(1 for e in sel if e["max"] >= 5) / n
                hit10 = sum(1 for e in sel if e["max"] >= 10) / n
                crash = sum(1 for e in sel if e["last"] < 0.1) / n
                m12 = statistics.median(net(e["r12"]) for e in sel)
                m5 = statistics.median(net(e["last"]) for e in sel)
                ev = [net(e["evalue"]) for e in sel]
                self.log(f"PENNYSTOCK {g} | {name} | {n} | {hit3 * 100:.1f}% | {hit5 * 100:.1f}% | {hit10 * 100:.1f}% | "
                         f"{crash * 100:.1f}% | {pct(m12)} | {pct(m5)} | {pct(statistics.median(ev))} | "
                         f"{pct(statistics.fmean(ev))}")
        for g, label in GROUPS.items():
            self.log(f"PENNYSTOCK key {g}: {label}")
