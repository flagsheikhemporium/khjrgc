# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 04: winners by year and by metric (2000-2025)
#
# Part 1 (YEAR rows): each entry year 2000-2024 separately. Groups: BASE = all liquid stocks under $5,
#   K10 = Tenbagger Screen, TOP = Tenbagger Screen + P/B < 0.5. The last years do not yet have 5 years of
#   follow-up, so the 12- and 24-month results are the comparable ones.
# Part 2 (Q rows): WHICH metrics predicted a winner? All sub-$5 stocks with fundamentals are divided into
#   quintiles by each metric (Q1 smallest ... Q5 largest). Winner = the price at least tripled within
#   24 months. Compared over 2000-09, 2010-20 and 2021-23.
# Prices split-adjusted, costs 3%, delisted included.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

HORIZON = 60
COST = 0.03
MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12
PERIODS = [("00-09", 2000, 2009), ("10-20", 2010, 2020), ("21-23", 2021, 2023)]
FEATURES = [
    ("pb", "P/B"),
    ("fcf", "FCF yield"),
    ("cap", "Market cap"),
    ("price", "Price"),
    ("mom6", "Price change 6 mo"),
    ("low", "Distance from 12-month low"),
    ("revg", "Revenue growth 1y"),
    ("roe", "ROE"),
    ("dv", "Daily dollar volume"),
]


def _val(fn):
    try:
        v = fn()
        if v is None or v != v:      # NaN
            return None
        return float(v)
    except Exception:
        return None


class GemsByYearStudy(QCAlgorithm):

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
        self.everything = []          # all entries (unfinished ones too)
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
            if not (0 < f.price < 5 and f.dollar_volume > MIN_DOLLAR_VOL):
                continue
            fund = f.has_fundamental_data
            fy = _val(lambda: f.valuation_ratios.fcf_yield) if fund else None
            pb = _val(lambda: f.valuation_ratios.pb_ratio) if fund else None
            cap = _val(lambda: f.market_cap) if fund else None
            low_ratio = adj / min(h) if len(h) >= 6 else None
            k10 = bool(fy and fy > 0 and pb and 0 < pb < 1 and low_ratio and low_ratio <= 1.25 and cap and 0 < cap < 5e8)
            feats = {
                "pb": pb if pb and pb > 0 else None,
                "fcf": fy,
                "cap": cap if cap and cap > 0 else None,
                "price": f.price,
                "mom6": (adj / h[-7] - 1) if len(h) >= 7 else None,
                "low": low_ratio,
                "revg": _val(lambda: f.operation_ratios.revenue_growth.one_year) if fund else None,
                "roe": _val(lambda: f.operation_ratios.roe.one_year) if fund else None,
                "dv": f.dollar_volume,
            }
            groups = ["BASE"]
            if k10:
                groups.append("K10")
                if pb < 0.5:
                    groups.append("TOP")
            for g in groups:
                prev = self.used.get((g, s))
                if prev is not None and self.mi - prev < DEDUPE_MONTHS:
                    continue
                self.used[(g, s)] = self.mi
                e = {"g": g, "y": self.time.year, "entry": adj, "m": 0, "max24": 1.0, "max": 1.0,
                     "last": 1.0, "r12": None, "r24": None, "rem": 1.0, "real": 0.0, "next": 2.0,
                     "e24": None, "done": False, "feat": feats if g == "BASE" and fund else None}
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
                e["max"] = max(e["max"], mult)
                if e["m"] <= 24:
                    e["max24"] = max(e["max24"], mult)
                while e["rem"] > 0 and mult >= e["next"]:
                    sold = e["rem"] * 0.5
                    e["real"] += sold * e["next"]
                    e["rem"] -= sold
                    e["next"] *= 2.0
                if e["m"] == 12:
                    e["r12"] = mult
                if e["m"] == 24:
                    e["r24"] = mult
                    e["e24"] = e["real"] + e["rem"] * mult
                if e["m"] >= HORIZON:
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
        # Delisted or 60 months complete: missing measuring points from the last price
        if e["r12"] is None:
            e["r12"] = e["last"]
        if e["r24"] is None:
            e["r24"] = e["last"]
            e["e24"] = e["real"] + e["rem"] * e["last"]
        e["done"] = True

    def on_end_of_algorithm(self):
        def net(x):
            return x * (1 - COST) - 1

        # ---------- Part 1: year by year ----------
        self.log("PENNYSTOCK YEAR | group: n, med 12mo, med 24mo, 3x within 24mo, E 24mo median")
        for y in range(2000, 2025):
            cells = []
            for g in ("BASE", "K10", "TOP"):
                # Entries of 2024 do not yet have 24 months of follow-up: 12-month result only (no bias)
                sel = [e for e in self.everything if e["g"] == g and e["y"] == y and e["r12"] is not None]
                if len(sel) < 5:
                    cells.append(f"{g} {len(sel)}")
                    continue
                m12 = statistics.median(net(e["r12"]) for e in sel)
                if y <= 2023:
                    m24 = statistics.median(net(e["r24"]) for e in sel)
                    h3 = sum(1 for e in sel if e["max24"] >= 3) / len(sel)
                    e24 = statistics.median(net(e["e24"]) for e in sel)
                    cells.append(f"{g} {len(sel)}: {m12 * 100:+.0f}% {m24 * 100:+.0f}% {h3 * 100:.0f}% E{e24 * 100:+.0f}%")
                else:
                    cells.append(f"{g} {len(sel)}: {m12 * 100:+.0f}% (12 mo only)")
            self.log(f"PENNYSTOCK YEAR {y} | " + " | ".join(cells))

        # ---------- Part 2: metrics by quintile ----------
        base = [e for e in self.everything if e["g"] == "BASE" and e["feat"] and e["r24"] is not None]
        self.log("PENNYSTOCK Q metric quintile (limits) | period: n, winners (3x 24mo) %, med 24mo")
        for key, label in FEATURES:
            vals = sorted(e["feat"][key] for e in base if e["feat"].get(key) is not None)
            if len(vals) < 500:
                self.log(f"PENNYSTOCK Q {label}: too little data ({len(vals)})")
                continue
            cuts = [vals[int(len(vals) * q / 5)] for q in range(1, 5)]
            for qi in range(5):
                lo = cuts[qi - 1] if qi > 0 else None
                hi = cuts[qi] if qi < 4 else None
                cells = []
                for name, y0, y1 in PERIODS:
                    sel = [e for e in base if y0 <= e["y"] <= y1 and e["feat"].get(key) is not None
                           and (lo is None or e["feat"][key] >= lo) and (hi is None or e["feat"][key] < hi)]
                    if len(sel) < 20:
                        cells.append(f"{name}: {len(sel)}")
                        continue
                    h3 = sum(1 for e in sel if e["max24"] >= 3) / len(sel)
                    m24 = statistics.median(net(e["r24"]) for e in sel)
                    cells.append(f"{name}: {len(sel)} {h3 * 100:.1f}% {m24 * 100:+.0f}%")
                rng = f"{'' if lo is None else f'{lo:.3g}'}..{'' if hi is None else f'{hi:.3g}'}"
                self.log(f"PENNYSTOCK Q {label} Q{qi + 1} ({rng}) | " + " | ".join(cells))
        self.log(f"PENNYSTOCK done: {len(self.everything)} entries, in metric analysis {len(base)}")
