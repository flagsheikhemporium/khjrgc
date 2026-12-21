# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 17: the whole system with $1,000. Each buy = ALWAYS 25% of free cash
#
# Example: cash $1,000 -> buy $250, cash $100 -> buy $25. Money from sales returns to cash. Whole shares only, costs
# included, 2000-2025. Screen as in Pennystock Tool + the only warning of study 16: a company with liabilities over
# 80% of assets is NOT bought. Signals of the same month are bought Top first, then by score.
#   E5     = half at 2x, 4x, 8x, 16x, the rest at 32x
#   DOUBLE = everything sold at 2x, money straight to the next buys
# Sets: ALL (Top first) and TOP (P/B below 0.5 only).
# With only a few stocks at a time, one run over 2000-2025 is largely luck. Therefore there are also 21 separate
# 5-year portfolios starting in January 2000, 2001, ..., 2020 to show the range of results.
# Costs as in study 07. Taxes and currency exchange are not included.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

START = 1000.0
FRAC = 0.25
MIN_BUY = 2.0     # in practice always bought (the $1 minimum fee is included and is a large share of small buys)
SLIP = 0.01
STEPS = 5
MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12
WINDOW_YEARS = 5
VARIANTS = [("E5", "ALL"), ("DOUBLE", "ALL"), ("E5", "TOP"), ("DOUBLE", "TOP")]


def _val(fn):
    try:
        v = fn()
        if v is None or v != v:
            return None
        return float(v)
    except Exception:
        return None


def ibkr_fee(value, n_shares, sell):
    """IBKR Pro Fixed: $0.005/share, minimum $1, maximum 1% of the trade value. Sales pay FINRA TAF and the SEC fee."""
    if value <= 0 or n_shares <= 0:
        return 0.0
    fee = min(max(0.005 * n_shares, 1.0), 0.01 * value)
    if sell:
        fee += min(0.000166 * n_shares, 8.30) + 0.0000278 * value
    return fee


class Portfolio:
    """Realistic portfolio: whole shares only. Buying price = price + 1% (spread), selling price = level - 1%.
    Half sales are rounded down to whole shares (half of 1 share cannot be sold)."""

    def __init__(self, rule, group, start_year, end_year):
        self.rule, self.group, self.y0, self.y1 = rule, group, start_year, end_year
        self.cash = START
        self.pos = []
        self.active = False
        self.done = False
        self.final = None
        self.buys = 0
        self.skipped = 0
        self.closed = []
        self.peak = START
        self.maxdd = 0.0
        self.fees = 0.0

    def _sell(self, p, n, px_adj):
        """Sells n whole shares. px_adj = split-adjusted sell level; real price = px_adj * ratio."""
        n = min(int(n), p["n"])
        if n <= 0:
            return
        raw_px = px_adj * p["ratio"] * (1 - SLIP)
        value = n * raw_px
        fee = ibkr_fee(value, n, True)
        self.cash += value - fee
        self.fees += fee
        p["n"] -= n
        p["got"] += value - fee

    def equity(self):
        return self.cash + sum(p["n"] * p["last"] * p["ratio"] * (1 - SLIP) for p in self.pos)

    def update(self, price_map, raw):
        keep = []
        for p in self.pos:
            px = price_map.get(p["sym"])
            if px is None:
                self._sell(p, p["n"], p["last"])          # delisted: at the last price
            else:
                p["last"] = px
                # ratio is kept at its value at entry: split-adjusted prices are converted to dollars of the buying day,
                # so a later split does not change the value of the shares (the total stays right)
                x = px / p["entry"]
                if self.rule == "DOUBLE":
                    if x >= 2.0:
                        self._sell(p, p["n"], 2.0 * p["entry"])
                else:
                    while p["n"] > 0 and x >= 2 ** (p["step"] + 1):
                        p["step"] += 1
                        lvl = 2 ** p["step"] * p["entry"]
                        self._sell(p, p["n"] if p["step"] >= STEPS else p["n"] // 2, lvl)
            if p["n"] > 0:
                keep.append(p)
            else:
                self.closed.append(p["got"] / p["cost"])
        self.pos = keep

    def buy(self, sig):
        if self.group == "TOP" and not sig["top"]:
            return
        budget = FRAC * self.cash            # always 25% of free cash
        raw_px = sig["raw"] * (1 + SLIP)     # real buying price (price + spread)
        n = int(budget // raw_px)            # whole shares only
        if n < 1:
            self.skipped += 1
            return
        value = n * raw_px
        fee = ibkr_fee(value, n, False)
        while n > 0 and value + fee > budget:  # the fee fits inside the 25%
            n -= 1
            value = n * raw_px
            fee = ibkr_fee(value, n, False)
        if n < 1 or value < MIN_BUY:
            self.skipped += 1
            return
        self.cash -= value + fee
        self.fees += fee
        self.buys += 1
        self.pos.append({"sym": sig["sym"], "entry": sig["adj"], "n": n, "step": 0, "last": sig["adj"],
                         "ratio": sig["raw"] / sig["adj"], "cost": value + fee, "got": 0.0})

    def step(self, year, price_map, raw, sigs, last_month_of_year):
        if self.done:
            return
        if not self.active:
            if year < self.y0:
                return
            self.active = True
        self.update(price_map, raw)
        for sig in sigs:
            self.buy(sig)
        eq = self.equity()
        self.peak = max(self.peak, eq)
        if self.peak > 0:
            self.maxdd = min(self.maxdd, eq / self.peak - 1)
        if last_month_of_year and year >= self.y1:
            self.final = eq
            self.done = True


class Portfolio1000Study(QCAlgorithm):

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
        self.whole = {v: Portfolio(v[0], v[1], 2000, 2025) for v in VARIANTS}
        self.windows = {v: [Portfolio(v[0], v[1], y, y + WINDOW_YEARS - 1) for y in range(2000, 2021)] for v in VARIANTS}

    def select(self, fundamentals):
        key = (self.time.year, self.time.month)
        if key == self.month_:
            return Universe.UNCHANGED
        self.month_ = key
        self.mi += 1
        fl = list(fundamentals)
        price_map, raw = {}, {}
        for f in fl:
            adj = f.adjusted_price
            if adj and adj > 0:
                price_map[f.symbol] = adj
                raw[f.symbol] = f.price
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
            ta = _val(lambda: f.financial_statements.balance_sheet.total_assets.value)
            tl = _val(lambda: f.financial_statements.balance_sheet.total_liabilities_net_minority_interest.value)
            if ta and ta > 0 and tl is not None and tl / ta > 0.8:
                continue   # bankruptcy warning (study 16): liabilities over 80% of assets
            prev = self.used.get(s)
            if prev is not None and self.mi - prev < DEDUPE_MONTHS:
                continue
            self.used[s] = self.mi
            top = pb < 0.5
            fy = (ocf - abs(capex or 0)) / cap
            score = 50 + (30 if top else 0) + (10 if fy > 0.25 else 0) + (10 if f.price < 1 else 0)
            sigs.append({"sym": s, "adj": adj, "raw": f.price, "top": top, "score": score})
        sigs.sort(key=lambda x: -x["score"])
        last_month = self.time.month == 12
        for v in VARIANTS:
            self.whole[v].step(self.time.year, price_map, raw, sigs, last_month)
            for w in self.windows[v]:
                w.step(self.time.year, price_map, raw, sigs, last_month)
        return []

    def on_end_of_algorithm(self):
        def pc(x):
            return "-" if x is None else f"{x * 100:+.1f}%"

        self.log("PENNYSTOCK 1000 rule set | whole 2000-2025: final value, annual return, max drawdown, buys, "
                 "winning trades %, costs")
        for v in VARIANTS:
            sk = self.whole[v]
            end = sk.final if sk.final is not None else sk.equity()
            cagr = (end / START) ** (1 / 26) - 1 if end > 0 else None
            wins = sum(1 for x in sk.closed if x > 1) / len(sk.closed) if sk.closed else None
            self.log(f"PENNYSTOCK 1000 {v[0]} {v[1]} | {end:,.0f}$ | {pc(cagr)}/yr | DD {pc(sk.maxdd)} | buys {sk.buys} | "
                     f"skipped (cannot afford 1 share) {sk.skipped} | winners {pc(wins)} | costs {sk.fees:,.0f}$")
        self.log("PENNYSTOCK 5Y rule set | 21 five-year portfolios (start 2000...2020): worst, 25%, median, "
                 "75%, best, ended at a loss")
        for v in VARIANTS:
            finals = sorted(w.final if w.final is not None else w.equity() for w in self.windows[v])
            n = len(finals)
            q = lambda p: finals[min(n - 1, int(p * (n - 1) + 0.5))]
            loss = sum(1 for x in finals if x < START)
            self.log(f"PENNYSTOCK 5Y {v[0]} {v[1]} | {finals[0]:,.0f}$ | {q(0.25):,.0f}$ | {statistics.median(finals):,.0f}$ | "
                     f"{q(0.75):,.0f}$ | {finals[-1]:,.0f}$ | at a loss {loss}/{n}")
        for v in VARIANTS:
            rows = " ".join(f"{w.y0}:{(w.final if w.final is not None else w.equity()):,.0f}" for w in self.windows[v])
            self.log(f"PENNYSTOCK 5Y_RUNS {v[0]} {v[1]} | {rows}")
