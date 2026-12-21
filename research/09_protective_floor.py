# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 09: rule E5 + protective floor (2000-2025)
#
# Question: once the price has been at, say, 4x, is it better to sell the rest if it slides back (e.g. to
# 2.5x) or to hold on as rule E5 does?
# Rules (all with the same ladder: half at 2x, 4x, 8x, 16x and the rest at 32x):
#   E5  = no floor (the rule in use)
#   FA  = after 4x: sell the rest if the price falls to 62.5% of the highest level reached
#         (4x -> floor 2.5x, 8x -> 5x, 16x -> 10x)
#   FB  = after 4x: sell the rest if the price falls to the previous level (4x -> 2x, 8x -> 4x)
#   FC  = like FA but already after 2x (2x -> floor 1.25x)
#   FD  = after 4x: sell the rest if the price falls 50% from its peak (trailing)
# Part A (TRADE rows): each signal separately. 2000-09 and 2010-20 followed 5 years, 2021-23 24 months. The
#   remainder is valued at the end of the follow-up. Costs 3%.
# Part B (PORTFOLIO rows): $100,000, each buy 10% of remaining cash, broker costs and 1% spread per trade.
# Part C (REGRET rows): when the floor sold, how often did the price later (within 5 years) rise back above
#   the highest level reached? A high figure = the floor sold too early.
# Prices at the start of the month: the floor is checked and executed at the monthly price (a real stop order
# would trigger earlier, so this is a cautious estimate).
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

START_CASH = 100000.0
SLIP = 0.01
COST = 0.03
MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12
MIN_BUY = 200.0
FRAC = 0.10
STEPS = 5
HORIZON = 60
GHOST_MONTHS = 60
PERIODS = [("00-09", 2000, 2009, 60), ("10-20", 2010, 2020, 60), ("21-23", 2021, 2023, 24)]

RULES = {
    "E5": "No floor (rule in use)",
    "FA": "After 4x floor at 62.5% of the highest level (4x->2.5x)",
    "FB": "After 4x floor at the previous level (4x->2x)",
    "FC": "After 2x floor at 62.5% of the highest level (2x->1.25x, 4x->2.5x)",
    "FD": "After 4x sell if 50% below the peak",
}
GROUPS = {"ALL": "Whole Tenbagger Screen", "TOP": "Top only (P/B < 0.5)", "BUY": "Buy only (P/B 0.5-1)"}


def _val(fn):
    try:
        v = fn()
        if v is None or v != v:
            return None
        return float(v)
    except Exception:
        return None


def floor_hit(rule, step, x, peak):
    """True if the floor triggers. step = number of levels sold, x = price / entry price."""
    if rule == "FA":
        return step >= 2 and x <= 0.625 * 2 ** step
    if rule == "FB":
        return step >= 2 and x <= 2 ** (step - 1)
    if rule == "FC":
        return step >= 1 and x <= 0.625 * 2 ** step
    if rule == "FD":
        return step >= 2 and x <= 0.5 * peak
    return False


def trade_value(rule, path, H):
    """Value of one trade (multiple of the entry price) at the end of the follow-up."""
    rem, real, step, peak = 1.0, 0.0, 0, 1.0
    p = path[:H]
    for x in p:
        peak = max(peak, x)
        while rem > 0 and x >= 2 ** (step + 1):
            step += 1
            lvl = 2 ** step
            sold = rem if step >= STEPS else rem * 0.5
            real += sold * lvl
            rem -= sold
        if rem > 0 and floor_hit(rule, step, x, peak):
            return real + rem * x
        if rem <= 0:
            return real
    last = p[-1] if p else 1.0
    return real + rem * last


def ibkr_fee(value, raw_price, sell):
    if value <= 0:
        return 0.0
    shares = value / raw_price if raw_price and raw_price > 0 else value
    fee = min(max(0.005 * shares, 1.0), 0.01 * value)
    if sell:
        fee += min(0.000166 * shares, 8.30) + 0.0000278 * value
    return fee


class Portfolio:
    def __init__(self, rule, group):
        self.rule, self.group = rule, group
        self.name = f"{rule} {group}"
        self.cash = START_CASH
        self.pos = []
        self.fees = 0.0
        self.buys = 0
        self.yearly = {}
        self.peak_eq = START_CASH
        self.maxdd = 0.0
        self.floor_sells = 0
        self.ghosts = []          # sold by the floor: followed to see whether the price rose back later
        self.regret = 0
        self.ghost_done = 0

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
            s = p["sym"]
            px = price_map.get(s)
            if px is None:
                self._sell(p, p["sh"], p["last"])
            else:
                p["last"] = px
                if raw.get(s):
                    p["ratio"] = raw[s] / px
                x = px / p["entry"]
                p["peak"] = max(p["peak"], x)
                while p["sh"] > 1e-9 and x >= 2 ** (p["step"] + 1):
                    p["step"] += 1
                    lvl = 2 ** p["step"]
                    self._sell(p, p["sh"] if p["step"] >= STEPS else p["sh"] * 0.5, lvl * p["entry"])
                if p["sh"] > 1e-9 and floor_hit(self.rule, p["step"], x, p["peak"]):
                    self.floor_sells += 1
                    self.ghosts.append({"sym": s, "target": 2 ** p["step"] * p["entry"], "m": 0})
                    self._sell(p, p["sh"], px)
            if p["sh"] > 1e-9:
                keep.append(p)
        self.pos = keep
        alive = []
        for g in self.ghosts:
            px = price_map.get(g["sym"])
            g["m"] += 1
            if px is not None and px >= g["target"]:
                self.regret += 1
                self.ghost_done += 1
            elif px is None or g["m"] >= GHOST_MONTHS:
                self.ghost_done += 1
            else:
                alive.append(g)
        self.ghosts = alive

    def equity(self):
        return self.cash + sum(p["sh"] * p["last"] * (1 - SLIP) for p in self.pos)

    def buy(self, sig):
        if self.group == "TOP" and not sig["top"]:
            return
        if self.group == "BUY" and sig["top"]:
            return
        size = FRAC * self.cash
        fee = ibkr_fee(size, sig["raw"] * (1 + SLIP), False)
        if size < MIN_BUY or self.cash < size + fee:
            return
        self.cash -= size + fee
        self.fees += fee
        self.buys += 1
        self.pos.append({"sym": sig["sym"], "entry": sig["adj"], "sh": size / (sig["adj"] * (1 + SLIP)),
                         "step": 0, "peak": 1.0, "last": sig["adj"], "ratio": sig["raw"] / sig["adj"]})

    def mark(self, year, first_of_year):
        eq = self.equity()
        self.peak_eq = max(self.peak_eq, eq)
        if self.peak_eq > 0:
            self.maxdd = min(self.maxdd, eq / self.peak_eq - 1)
        if first_of_year:
            self.yearly[year] = eq


class ProtectiveFloorStudy(QCAlgorithm):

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
        self.open = {}          # part A: paths of trades
        self.everything = []
        self.portfolios = [Portfolio(r, g) for r in RULES for g in GROUPS]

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
            if len(sh) >= 13 and sh[0] and sh[-1] and sh[-1] / sh[0] - 1 > 0.10:
                continue
            prev = self.used.get(s)
            if prev is not None and self.mi - prev < DEDUPE_MONTHS:
                continue
            self.used[s] = self.mi
            top = pb < 0.5
            score = 50 + (30 if top else 0) + (10 if fy > 0.25 else 0) + (10 if f.price < 1 else 0)
            sigs.append({"sym": s, "adj": adj, "raw": f.price, "top": top, "score": score})
            e = {"y": self.time.year, "entry": adj, "path": [], "done": False, "top": top}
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

        self.log("PENNYSTOCK TRADE rule set | period: n, median, average, winners %")
        for rule in RULES:
            for gname in GROUPS:
                cells = []
                for name, y0, y1, H in PERIODS:
                    sel = [e for e in self.everything if y0 <= e["y"] <= y1 and (e["done"] or len(e["path"]) >= H)
                           and (gname == "ALL" or (gname == "TOP") == e["top"])]
                    if len(sel) < 10:
                        cells.append(f"{name}: {len(sel)}")
                        continue
                    rets = [trade_value(rule, e["path"], H) * (1 - COST) - 1 for e in sel]
                    cells.append(f"{name}: {len(sel)} {statistics.median(rets) * 100:+.0f}% "
                                f"ka{statistics.fmean(rets) * 100:+.0f}% {sum(1 for r in rets if r > 0) / len(rets) * 100:.0f}%")
                self.log(f"PENNYSTOCK TRADE {rule} {gname} | " + " | ".join(cells))

        self.log("PENNYSTOCK PORTFOLIO rule set | final value, CAGR, 00-09, 10-20, 21-25, max drawdown, buys, costs, "
                 "floor sales, regret (later rose back above the peak level) %")
        for sk in self.portfolios:
            end = sk.equity()
            y = sk.yearly
            reg = (sk.regret / sk.ghost_done) if sk.ghost_done else None
            self.log(f"PENNYSTOCK PORTFOLIO {sk.name} | {end:,.0f}$ | CAGR {pc(cagr(START_CASH, end, 26))} | "
                     f"00-09 {pc(cagr(y.get(2000), y.get(2010), 10))} | 10-20 {pc(cagr(y.get(2010), y.get(2021), 11))} | "
                     f"21-25 {pc(cagr(y.get(2021), end, 5))} | DD {pc(sk.maxdd)} | buys {sk.buys} | "
                     f"costs {sk.fees:,.0f}$ | floor {sk.floor_sells} | regret {pc(reg)}")
        for k, v in RULES.items():
            self.log(f"PENNYSTOCK key {k}: {v}")
        for k, v in GROUPS.items():
            self.log(f"PENNYSTOCK key {k}: {v}")
