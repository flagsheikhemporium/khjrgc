# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 02: the Tenbagger Screen, 25 years (2000-2025)
#
# Question: which stocks under $5 rose 3-, 5- or 10-fold within 5 years, and could they have been
# recognised in advance? The groups were chosen BEFORE the run on the basis of research
# (Yartseva 2025: free cash flow, valuation, buying near the low, small company).
#
# On the first day of each month the whole US stock list is read (stocks delisted later included) and
# every candidate is followed for 60 months. Prices are split-adjusted, so reverse splits do not show
# as returns.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

GROUPS = {
    "BASE": "All liquid under $5 (benchmark)",
    "FCF": "Free cash flow > 0",
    "PB": "P/B < 1 (cheaper than equity)",
    "LOW": "Near the 12-month low",
    "FCF_PB": "FCF > 0 and P/B < 1",
    "K10": "Tenbagger Screen: FCF > 0, P/B < 1, near the low, market cap < $500M",
}
HORIZON = 60          # follow-up months
COST = 0.03           # round-trip costs and spread in penny stocks
MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12    # same stock in the same group at most once a year
PERIODS = [("2000-2009", 2000, 2009), ("2010-2020", 2010, 2020), ("2000-2020", 2000, 2020)]


class TenbaggerScreenStudy(QCAlgorithm):

    def initialize(self):
        self.set_start_date(2000, 1, 1)
        self.set_end_date(2025, 12, 31)
        self.set_cash(100000)
        self.add_equity("SPY", Resolution.DAILY)
        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe(self.select)
        self.month_ = None
        self.mi = 0                 # month counter
        self.hist = {}              # symbol -> last 12 monthly (adjusted) prices
        self.open = {}              # symbol -> entries being followed
        self.done = []
        self.used = {}            # (group, symbol) -> month counter

    # ---------- monthly sample ----------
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
            groups = ["BASE"]
            fund = f.has_fundamental_data
            fcf = fund and (f.valuation_ratios.fcf_yield or 0) > 0
            pb = fund and 0 < (f.valuation_ratios.pb_ratio or 0) < 1
            low = len(h) >= 6 and adj <= 1.25 * min(h)
            small = fund and 0 < (f.market_cap or 0) < 5e8
            if fcf:
                groups.append("FCF")
            if pb:
                groups.append("PB")
            if low:
                groups.append("LOW")
            if fcf and pb:
                groups.append("FCF_PB")
            if fcf and pb and low and small:
                groups.append("K10")
            for g in groups:
                prev = self.used.get((g, s))
                if prev is not None and self.mi - prev < DEDUPE_MONTHS:
                    continue
                self.used[(g, s)] = self.mi
                self.open.setdefault(s, []).append({
                    "g": g, "y": self.time.year, "t": s.value, "entry": adj, "m": 0,
                    "max": 1.0, "last": 1.0, "r12": None, "r36": None,
                    "rem": 1.0, "real": 0.0, "next": 2.0, "dead": False, "done": False,
                })
        return []

    # ---------- follow-up ----------
    def _update(self, price_map):
        gone_list = []
        for s, items in self.open.items():
            p = price_map.get(s)
            remaining = []
            for e in items:
                if p is None:
                    # The stock disappeared from the list: delisting, bankruptcy or acquisition
                    e["dead"] = True
                    self._valmis(e)
                    continue
                e["m"] += 1
                mult = p / e["entry"]
                e["last"] = mult
                e["max"] = max(e["max"], mult)
                # Rule E: whenever the price doubles, half of the remainder is sold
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
        e["done"] = True
        self.done.append(e)

    # ---------- summary ----------
    def on_end_of_algorithm(self):
        def net(x):
            return x * (1 - COST) - 1

        def pct(x):
            return f"{x * 100:+.0f}%"

        self.log("PENNYSTOCK group | period | n | 3x | 5x | 10x | crashed >90% | med 12mo | med 36mo | med 5y | E med | E avg")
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
                m36 = statistics.median(net(e["r36"]) for e in sel)
                m5 = statistics.median(net(e["last"]) for e in sel)
                ev = [net(e["evalue"]) for e in sel]
                self.log(f"PENNYSTOCK {g} | {name} | {n} | {hit3 * 100:.1f}% | {hit5 * 100:.1f}% | {hit10 * 100:.1f}% | "
                         f"{crash * 100:.1f}% | {pct(m12)} | {pct(m36)} | {pct(m5)} | {pct(statistics.median(ev))} | "
                         f"{pct(statistics.fmean(ev))}")
        for g, label in GROUPS.items():
            self.log(f"PENNYSTOCK key {g}: {label}")
        # Examples: the largest winners of the screen
        best = sorted((e for e in self.done if e["g"] == "K10"), key=lambda e: -e["max"])[:15]
        for e in best:
            self.log(f"PENNYSTOCK example K10 {e['t']} {e['y']}: peak {e['max']:.1f}x, after 5y {e['last']:.1f}x, "
                     f"rule E {e['evalue']:.1f}x")
        self.log(f"PENNYSTOCK follow-up complete: {len(self.done)} entries, in progress {sum(len(v) for v in self.open.values())}")
