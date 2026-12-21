# region imports
from AlgorithmImports import *
from collections import deque
# endregion

# Study 13: RECONCILIATION. Does Pennystock Tool find the same stocks as the 25-year study?
#
# 1. Run on the server:   sudo pennystock-cli k10-history
# 2. Open the file:       sudo cat /var/lib/pennystock/k10_history.txt
# 3. Replace the PENNYSTOCK = {...} block below with the contents of the file.
# 4. Press Backtest and read the PENNYSTOCK rows in the log.
#
# The comparison is made on the first trading day of each month with the same core conditions as the studies:
# under $5, daily dollar volume > $100,000, FCF > 0, 0 < P/B < 1, market cap < $500M, at most 25% above the
# 12-month low, revenue growth <= 37%/yr, share count growth <= 10%/yr.
# "core" = Pennystock Tool with the same conditions, "full" = its real signal (plus data check and risk flags).
# The output holds only tickers and which condition differed. No raw data is exported.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

PENNYSTOCK = {
    # REPLACE THIS BLOCK with the server file /var/lib/pennystock/k10_history.txt
    "2025-01": {"core": [], "full": []},
}

# The last line of the server file (PENNYSTOCK_COV = [...]) is also pasted: replace this line with it.
PENNYSTOCK_COV = []

# QuantConnect limits a file to 32,000 characters: the data may be in its own file pennystock_data.py
# (tickers separated by spaces). Without that file the values above are used.
try:
    from pennystock_data import PENNYSTOCK, PENNYSTOCK_COV
except ImportError:
    pass


def _set(x):
    return set(x.split()) if isinstance(x, str) else set(x)


MIN_DOLLAR_VOL = 100000
SHOW = 6    # how many differing tickers are shown per month (QuantConnect's log limit is 10 kB)


def _val(fn):
    try:
        v = fn()
        if v is None or v != v:
            return None
        return float(v)
    except Exception:
        return None


class ReconciliationStudy(QCAlgorithm):

    def initialize(self):
        months = sorted(PENNYSTOCK)
        y, m = int(months[0][:4]), int(months[0][5:7])
        # 13 months earlier, so that the 12-month low and share count change can be calculated
        self.set_start_date(y - 1, m, 1)
        ly, lm = int(months[-1][:4]), int(months[-1][5:7])
        self.set_end_date(ly + (1 if lm == 12 else 0), 1 if lm == 12 else lm + 1, 5)
        self.set_cash(100000)
        self.add_equity("SPY", Resolution.DAILY)
        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe(self.select)
        self.month_ = None
        self.hist = {}
        self.stocks = {}
        self.result = {"core": [0, 0, 0], "full": [0, 0, 0]}   # Pennystock Tool, QC, both
        self.cov = _set(PENNYSTOCK_COV)
        self.qc_uncovered = 0   # found by QC, but Pennystock Tool had no data on the company (not a calculation error)
        self.reasons = {}
        self.rows = []   # printed AFTER the summary so that the log limit does not cut the summary

    def select(self, fundamentals):
        key = (self.time.year, self.time.month)
        if key == self.month_:
            return Universe.UNCHANGED
        self.month_ = key
        mk = f"{self.time.year}-{self.time.month:02d}"
        qc, info = set(), {}
        for f in fundamentals:
            s = f.symbol
            adj = f.adjusted_price
            if not adj or adj <= 0:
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
            if mk not in PENNYSTOCK or not f.has_fundamental_data or not (0 < f.price < 10):
                continue
            fy = _val(lambda: f.valuation_ratios.fcf_yield)
            pb = _val(lambda: f.valuation_ratios.pb_ratio)
            revg = _val(lambda: f.operation_ratios.revenue_growth.one_year)
            fails = []
            if not f.price < 5:
                fails.append("price>=5")
            if not f.dollar_volume > MIN_DOLLAR_VOL:
                fails.append("volume")
            # A missing value is kept apart from a negative one: missing = the study data does not cover the company
            if fy is None:
                fails.append("FCF-missing")
            elif fy <= 0:
                fails.append("FCF<=0")
            if pb is None:
                fails.append("P/B-missing")
            elif not 0 < pb < 1:
                fails.append(f"P/B {pb:.2f}")
            if not (cap and 0 < cap < 5e8):
                fails.append("mcap")
            if not (len(h) >= 6 and adj <= 1.25 * min(h)):
                fails.append("not near low" if len(h) >= 6 else "history<6mo")
            if not (revg is None or revg <= 0.37):
                fails.append("growth")
            if len(sh) >= 13 and sh[0] and sh[-1] and sh[-1] / sh[0] - 1 > 0.10:
                fails.append("dilution")
            t = s.value
            info[t] = fails
            if not fails:
                qc.add(t)
        if mk in PENNYSTOCK:
            for kind in PENNYSTOCK[mk]:
                self.result.setdefault(kind, [0, 0, 0])
                dn = _set(PENNYSTOCK[mk][kind])
                both = dn & qc
                self.result[kind][0] += len(dn)
                self.result[kind][1] += len(qc)
                self.result[kind][2] += len(both)
                if kind == "core":
                    only_dn = sorted(dn - qc)
                    only_qc = sorted(qc - dn)
                    if self.cov:
                        self.qc_uncovered += sum(1 for t in only_qc if t not in self.cov)
                        only_qc = [t for t in only_qc if t in self.cov]   # only those evaluated by Pennystock Tool are listed
                    jacc = len(both) / len(dn | qc) if dn | qc else 1.0
                    self.rows.append(f"PENNYSTOCK MONTH {mk} | Pennystock Tool {len(dn)} | QC {len(qc)} | both {len(both)} | "
                             f"overlap {jacc * 100:.0f} %")
                    if only_dn:
                        txt = ", ".join(f"{t}({'/'.join(info[t]) if t in info else 'not in QC'})" for t in only_dn[:SHOW])
                        self.rows.append(f"PENNYSTOCK ONLY_PENNYSTOCK {mk} | {txt}")
                    if only_qc:
                        self.rows.append(f"PENNYSTOCK ONLY_QC {mk} | {', '.join(only_qc[:SHOW])}")
                    for t in only_dn:
                        for r in (info.get(t) or ["not in QC"]):
                            k = "P/B" if r.startswith("P/B ") else r
                            self.reasons[k] = self.reasons.get(k, 0) + 1
        return []

    def on_end_of_algorithm(self):
        desc = {"core": "Pennystock Tool now (12-month FCF, 20-day volume)", "full": "Pennystock Tool signal", "fa": "fiscal-year FCF",
                  "dv": "1-day volume", "fadv": "fiscal-year FCF + 1-day volume"}
        for kind in self.result:
            dn, qc, both = self.result[kind]
            self.log(f"PENNYSTOCK JACCARD {kind} ({desc.get(kind, kind)}) | {both / (dn + qc - both) * 100 if dn + qc - both else 0:.0f} %")
            self.log(f"PENNYSTOCK SUMMARY {kind} | Pennystock Tool {dn} | QC {qc} | both {both} | "
                     f"of Pennystock Tool's finds in QC {both / dn * 100 if dn else 0:.0f} % | "
                     f"of QC's finds in Pennystock Tool {both / qc * 100 if qc else 0:.0f} %")
        dn, qc, both = self.result["core"]
        if self.cov:
            evaluated = qc - self.qc_uncovered
            self.log(f"PENNYSTOCK COVERAGE | of QC's finds {self.qc_uncovered} were companies without data in Pennystock Tool "
                     f"(history, funds, foreign) | of the QC finds it evaluated, Pennystock Tool found "
                     f"{both / evaluated * 100 if evaluated else 0:.0f} %")
        self.log("PENNYSTOCK REASONS Pennystock Tool only (why QC rejected) | "
                 + ", ".join(f"{k} {v}" for k, v in sorted(self.reasons.items(), key=lambda x: -x[1])))
        for r in self.rows:
            self.log(r)
