# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 07: the Tenbagger Screen as a real portfolio 2000-2025, broker costs included
#
# Each portfolio starts with $100,000. Every signal is bought for $1,000 (or 1% of the portfolio value) if
# there is cash. Money from sales returns to cash and is used for the next signals. This shows which wins
# in practice: the long-holding rule E (money tied up) or the quick Graham rule (money circulates).
# Exit rules:
#   E1 = sell everything at the double (2x)
#   E2 = half at 2x, the rest at 4x
#   E3 = half at 2x and 4x, the rest at 8x
#   E4 = half at 2x, 4x, 8x, the rest at 16x
#   E5 = half at 2x, 4x, 8x, 16x, the rest at 32x   (the rule in use)
#   EINF = half at every double, the remainder is never sold
#   GRAHAM = sell everything at +50% or after 24 months
# Screen: under $5, daily dollar volume > $100,000, FCF > 0, 0 < P/B < 1, market cap < $500M, at most 25%
# above the 12-month low, revenue growth <= 37%/yr, share count growth <= 10%/yr, the same company at most
# once in 12 months. Top = P/B < 0.5.
# Costs (modelled on IBKR Pro Fixed): $0.005/share, minimum $1, maximum 1% of the trade. Sales also pay
# FINRA TAF $0.000166/share (max $8.30) and an SEC fee of 0.00278%. A spread of 1% per trade is added,
# because the gap between bid and ask is a real cost in penny stocks. Taxes are not included.
# Prices at the start of the month (split-adjusted), sales at the level price (limit order), a delisted
# stock is sold at its last price.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

START_CASH = 100000.0
SLIP = 0.01
MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12

RULES = {
    "E1": "Sell everything at the double",
    "E2": "Half at 2x, the rest at 4x",
    "E3": "Half at 2x and 4x, the rest at 8x",
    "E4": "Half at 2x, 4x, 8x, the rest at 16x",
    "E5": "Half at 2x, 4x, 8x, 16x, the rest at 32x (rule in use)",
    "EINF": "Half at every double, the remainder is never sold",
    "GRAHAM": "Sell everything at +50% or after 24 mo",
}
SIZES = {"1000": "$1,000 per buy", "1PCT": "1% of portfolio value per buy"}
GROUPS = {"ALL": "Whole Tenbagger Screen", "TOP": "Top only (P/B < 0.5)", "BUY": "Buy only (P/B 0.5-1)"}


def _val(fn):
    try:
        v = fn()
        if v is None or v != v:
            return None
        return float(v)
    except Exception:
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
    def __init__(self, rule, size, group):
        self.rule, self.size, self.group = rule, size, group
        self.name = f"{rule} {size} {group}"
        self.cash = START_CASH
        self.pos = []
        self.fees = 0.0
        self.buys = self.skipped = 0
        self.closed = []          # (received / invested) for closed trades
        self.yearly = {}
        self.peak = START_CASH
        self.maxdd = 0.0

    def steps_max(self):
        if self.rule == "EINF":
            return None
        return int(self.rule[1:])

    def _sell(self, p, shares, px):
        shares = min(shares, p["sh"])
        if shares <= 0:
            return
        value = shares * px * (1 - SLIP)
        fee = ibkr_fee(value, px * p["ratio"], True)
        self.cash += value - fee
        self.fees += fee
        p["sh"] -= shares
        p["got"] += value - fee

    def update(self, price_map, raw):
        keep = []
        for p in self.pos:
            s = p["sym"]
            px_now = price_map.get(s)
            if px_now is None:
                self._sell(p, p["sh"], p["last"])      # delisted
            else:
                p["last"] = px_now
                if raw.get(s):
                    p["ratio"] = raw[s] / px_now
                p["m"] += 1
                if self.rule == "GRAHAM":
                    if px_now >= 1.5 * p["entry"]:
                        self._sell(p, p["sh"], 1.5 * p["entry"])
                    elif p["m"] >= 24:
                        self._sell(p, p["sh"], px_now)
                else:
                    n = self.steps_max()
                    while p["sh"] > 1e-9 and px_now >= p["nxt"]:
                        p["step"] += 1
                        if n and p["step"] >= n:
                            self._sell(p, p["sh"], p["nxt"])
                        else:
                            self._sell(p, p["sh"] * 0.5, p["nxt"])
                        p["nxt"] *= 2.0
            if p["sh"] > 1e-9:
                keep.append(p)
            else:
                self.closed.append(p["got"] / p["cost"])
        self.pos = keep

    def equity(self):
        return self.cash + sum(p["sh"] * p["last"] * (1 - SLIP) for p in self.pos)

    def buy(self, sig, eq):
        if self.group == "TOP" and not sig["top"]:
            return
        if self.group == "BUY" and sig["top"]:
            return
        size = 1000.0 if self.size == "1000" else 0.01 * eq
        px = sig["adj"] * (1 + SLIP)
        fee = ibkr_fee(size, sig["raw"] * (1 + SLIP), False)
        if self.cash < size + fee or size < 50:
            self.skipped += 1
            return
        self.cash -= size + fee
        self.fees += fee
        self.buys += 1
        self.pos.append({"sym": sig["sym"], "entry": sig["adj"], "sh": size / px, "nxt": 2.0 * sig["adj"],
                         "step": 0, "m": 0, "last": sig["adj"], "ratio": sig["raw"] / sig["adj"],
                         "cost": size + fee, "got": 0.0})

    def mark(self, year, first_of_year):
        eq = self.equity()
        self.peak = max(self.peak, eq)
        if self.peak > 0:
            self.maxdd = min(self.maxdd, eq / self.peak - 1)
        if first_of_year:
            self.yearly[year] = eq
        return eq


class Portfolio100kStudy(QCAlgorithm):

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
        self.signal_counts = {}
        self.portfolios = []
        for r in RULES:
            for sz in SIZES:
                self.portfolios.append(Portfolio(r, sz, "ALL"))
        for r in ("E3", "E5", "EINF", "GRAHAM"):
            for g in ("TOP", "BUY"):
                self.portfolios.append(Portfolio(r, "1000", g))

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
                continue      # dilution over 10%/yr
            prev = self.used.get(s)
            if prev is not None and self.mi - prev < DEDUPE_MONTHS:
                continue
            self.used[s] = self.mi
            sigs.append({"sym": s, "adj": adj, "raw": f.price, "top": pb < 0.5})
        self.signal_counts[self.time.year] = self.signal_counts.get(self.time.year, 0) + len(sigs)
        for sk in self.portfolios:
            eq = sk.equity()
            for sig in sigs:
                sk.buy(sig, eq)
            sk.mark(self.time.year, first_of_year)
        return []

    def on_end_of_algorithm(self):
        def cagr(a, b, years):
            if not a or not b or a <= 0 or b <= 0 or years <= 0:
                return None
            return (b / a) ** (1 / years) - 1

        def pc(x):
            return "-" if x is None else f"{x * 100:+.1f}%"

        self.log("PENNYSTOCK signals by year | " + " ".join(f"{y}:{n}" for y, n in sorted(self.signal_counts.items())))
        self.log("PENNYSTOCK PORTFOLIO rule size set | final value, CAGR whole period, 00-09, 10-20, 21-25, max drawdown, "
                 "buys, skipped (no cash), costs, closed, winners %, 10x trades, open")
        for sk in self.portfolios:
            end = sk.equity()
            y = sk.yearly
            whole = cagr(START_CASH, end, 26)
            p1 = cagr(y.get(2000), y.get(2010), 10)
            p2 = cagr(y.get(2010), y.get(2021), 11)
            p3 = cagr(y.get(2021), end, 5)
            wins = sum(1 for x in sk.closed if x > 1) / len(sk.closed) if sk.closed else None
            ten = sum(1 for x in sk.closed if x >= 10)
            self.log(f"PENNYSTOCK PORTFOLIO {sk.name} | {end:,.0f}$ | CAGR {pc(whole)} | 00-09 {pc(p1)} | 10-20 {pc(p2)} | "
                     f"21-25 {pc(p3)} | DD {pc(sk.maxdd)} | buys {sk.buys} | skipped {sk.skipped} | "
                     f"costs {sk.fees:,.0f}$ | closed {len(sk.closed)} | winners {pc(wins)} | 10x {ten} | "
                     f"open {len(sk.pos)}")
        for sk in self.portfolios:
            if sk.group != "ALL" or sk.size != "1000":
                continue
            ys = sorted(sk.yearly)
            vals = [sk.yearly[k] for k in ys] + [sk.equity()]
            rets = [f"{ys[i]}:{(vals[i + 1] / vals[i] - 1) * 100:+.0f}" for i in range(len(ys)) if vals[i] > 0]
            self.log(f"PENNYSTOCK YEARS {sk.name} | " + " ".join(rets))
        for k, v in RULES.items():
            self.log(f"PENNYSTOCK key {k}: {v}")
        for k, v in SIZES.items():
            self.log(f"PENNYSTOCK key {k}: {v}")
        for k, v in GROUPS.items():
            self.log(f"PENNYSTOCK key {k}: {v}")
