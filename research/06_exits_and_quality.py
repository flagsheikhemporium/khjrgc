# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 06: exit rules and quality metrics inside the Tenbagger Screen (2000-2025)
#
# Screen = under $5, FCF > 0, P/B < 1, at most 25% above the 12-month low, market cap < $500M, revenue
# growth at most 37%/yr.
# Part A (EXIT rows): same entry, different exit rule. 2000-09 and 2010-20 are followed for 5 years,
#   2021-23 only 24 months (longer data does not exist yet).
# Part B (QUALITY rows): yes/no splits by quality metrics inside the screen (24-month result, all periods).
# Prices split-adjusted, monthly closes, costs 3%, delisted included.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

COST = 0.03
MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12
HORIZON = 60
PERIODS = [("00-09", 2000, 2009, 60), ("10-20", 2010, 2020, 60), ("21-23", 2021, 2023, 24)]

EXITS = {
    "E": "Rule E: sell half at every double, hold the rest (value at the end of the horizon)",
    "HOLD12": "Hold 12 mo",
    "HOLD24": "Hold 24 mo",
    "HOLD60": "Hold 5 y",
    "GRAHAM": "Graham: sell at +50% or after 24 mo",
    "DOUBLE": "Sell everything at the double, otherwise hold 5 y",
    "STOP30": "Trailing stop: sell at 30% below the peak, otherwise hold 5 y",
    "E_STOP50": "Rule E + sell the rest if the price falls 50% from its peak after the first double",
}

QUALITY = {
    "DEBT_LOW": "Debt / equity below 0.5",
    "DEBT_HIGH": "Debt / equity at least 0.5",
    "LIQUIDITY_GOOD": "Current ratio at least 1.5",
    "LIQUIDITY_WEAK": "Current ratio below 1.5",
    "MARGIN_GOOD": "Gross margin at least 30%",
    "MARGIN_WEAK": "Gross margin below 30%",
    "ROIC_POS": "Return on capital (ROIC) positive",
    "ROIC_NEG": "Return on capital (ROIC) negative",
    "CHEAP_EBITDA": "EV/EBITDA 0-5 (Magic Formula style cheapness)",
    "EXPENSIVE_EBITDA": "EV/EBITDA over 5 or negative",
    "DIVIDEND": "Pays a dividend",
    "NO_DIVIDEND": "No dividend",
    "BUYBACK": "Share count down at least 2% over 12 mo",
    "DILUTION": "Share count up over 10% over 12 mo",
    "SHARES_STABLE": "Share count -2%...+10%",
}


def _val(fn):
    try:
        v = fn()
        if v is None or v != v:
            return None
        return float(v)
    except Exception:
        return None


def _hold(path, k):
    if not path:
        return 1.0
    return path[min(k, len(path)) - 1]


def exit_value(rule, path, H):
    """Value (multiple of the entry price) and holding time in months. path = monthly closes / entry price."""
    p = path[:H]
    if rule.startswith("HOLD"):
        k = min(int(rule[4:]), H)
        return _hold(p, k), min(k, len(p) or 1)
    if rule == "GRAHAM":
        for i, x in enumerate(p[:24]):
            if x >= 1.5:
                return 1.5, i + 1
        return _hold(p, 24), min(24, len(p) or 1)
    if rule == "DOUBLE":
        for i, x in enumerate(p):
            if x >= 2.0:
                return 2.0, i + 1
        return _hold(p, H), len(p) or 1
    if rule == "STOP30":
        peak = 1.0
        for i, x in enumerate(p):
            peak = max(peak, x)
            if x <= 0.7 * peak:
                return x, i + 1
        return _hold(p, H), len(p) or 1
    # E and E_STOP50
    rem, real, nxt, peak, doubled = 1.0, 0.0, 2.0, 1.0, False
    for i, x in enumerate(p):
        while rem > 0 and x >= nxt:
            sold = rem * 0.5
            real += sold * nxt
            rem -= sold
            nxt *= 2.0
            doubled = True
        peak = max(peak, x)
        if rule == "E_STOP50" and doubled and rem > 0 and x <= 0.5 * peak:
            return real + rem * x, i + 1
    return real + rem * _hold(p, H), len(p) or 1


class ExitsAndQualityStudy(QCAlgorithm):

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
        self.stocks = {}      # symbol -> 12 months of share counts (market cap / price)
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
            fy = _val(lambda: f.valuation_ratios.fcf_yield) or 0
            pb = _val(lambda: f.valuation_ratios.pb_ratio) or 0
            low = len(h) >= 6 and adj <= 1.25 * min(h)
            revg = _val(lambda: f.operation_ratios.revenue_growth.one_year)
            if not (fy > 0 and 0 < pb < 1 and low and cap and 0 < cap < 5e8 and (revg is None or revg <= 0.37)):
                continue
            prev = self.used.get(s)
            if prev is not None and self.mi - prev < DEDUPE_MONTHS:
                continue
            self.used[s] = self.mi
            q = []
            de = _val(lambda: f.operation_ratios.total_debt_equity_ratio.one_year)
            if de is not None:
                q.append("DEBT_LOW" if de < 0.5 else "DEBT_HIGH")
            cr = _val(lambda: f.operation_ratios.current_ratio.one_year)
            if cr is not None:
                q.append("LIQUIDITY_GOOD" if cr >= 1.5 else "LIQUIDITY_WEAK")
            gm = _val(lambda: f.operation_ratios.gross_margin.one_year)
            if gm is not None:
                q.append("MARGIN_GOOD" if gm >= 0.30 else "MARGIN_WEAK")
            roic = _val(lambda: f.operation_ratios.roic.one_year)
            if roic is not None:
                q.append("ROIC_POS" if roic > 0 else "ROIC_NEG")
            eve = _val(lambda: f.valuation_ratios.ev_to_ebitda)
            if eve is not None:
                q.append("CHEAP_EBITDA" if 0 < eve <= 5 else "EXPENSIVE_EBITDA")
            dy = _val(lambda: f.valuation_ratios.trailing_dividend_yield)
            if dy is not None:
                q.append("DIVIDEND" if dy > 0 else "NO_DIVIDEND")
            if len(sh) >= 13 and sh[0] and sh[-1]:
                chg = sh[-1] / sh[0] - 1
                q.append("BUYBACK" if chg <= -0.02 else "DILUTION" if chg > 0.10 else "SHARES_STABLE")
            e = {"y": self.time.year, "entry": adj, "path": [], "q": q, "done": False}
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
                    e["done"] = True        # delisted: the path ends at the last price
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

    def on_end_of_algorithm(self):
        def net(x):
            return x * (1 - COST) - 1

        def ok(e, H):
            return e["done"] or len(e["path"]) >= H

        self.log("PENNYSTOCK EXIT rule | period: n, median, average, winners %, holding time mo (median)")
        for rule, label in EXITS.items():
            cells = []
            for name, y0, y1, H in PERIODS:
                sel = [e for e in self.everything if y0 <= e["y"] <= y1 and ok(e, H)]
                if len(sel) < 10:
                    cells.append(f"{name}: {len(sel)}")
                    continue
                vals = [exit_value(rule, e["path"], H) for e in sel]
                rets = [net(v) for v, _m in vals]
                months = statistics.median(m for _v, m in vals)
                cells.append(f"{name}: {len(sel)} {statistics.median(rets) * 100:+.0f}% avg{statistics.fmean(rets) * 100:+.0f}% "
                            f"{sum(1 for r in rets if r > 0) / len(rets) * 100:.0f}% {months:.0f}mo")
            self.log(f"PENNYSTOCK EXIT {rule} | " + " | ".join(cells))

        self.log("PENNYSTOCK QUALITY group | period (24 mo): n, median, rule E median, 3x hits %")
        base_lines = [("ALL", None)] + [(k, k) for k in QUALITY]
        for name_q, code in base_lines:
            cells = []
            for name, y0, y1, _H in PERIODS:
                sel = [e for e in self.everything if y0 <= e["y"] <= y1 and ok(e, 24) and (code is None or code in e["q"])]
                if len(sel) < 10:
                    cells.append(f"{name}: {len(sel)}")
                    continue
                r24 = [net(_hold(e["path"][:24], 24)) for e in sel]
                e24 = [net(exit_value("E", e["path"], 24)[0]) for e in sel]
                h3 = sum(1 for e in sel if e["path"] and max(e["path"][:24]) >= 3) / len(sel)
                cells.append(f"{name}: {len(sel)} {statistics.median(r24) * 100:+.0f}% E{statistics.median(e24) * 100:+.0f}% {h3 * 100:.0f}%")
            self.log(f"PENNYSTOCK QUALITY {name_q} | " + " | ".join(cells))
        for k, label in EXITS.items():
            self.log(f"PENNYSTOCK key {k}: {label}")
        for k, label in QUALITY.items():
            self.log(f"PENNYSTOCK key {k}: {label}")
