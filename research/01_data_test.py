# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
# region imports
from AlgorithmImports import *
# endregion

# Study 01: QuantConnect data test
#
# Checks three things about the free data:
#   1. How many stocks under $5 are there each year (2005-2025)?
#   2. Do they have fundamentals (free cash flow, P/B)?
#   3. Are delisted companies included? If they are, some of each year's sub-$5 stocks disappear from
#      the lists of later years. If nothing disappears, the data holds only current companies
#      (survivorship bias).
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.


class DataTestStudy(QCAlgorithm):

    def initialize(self):
        self.set_start_date(2005, 1, 1)
        self.set_end_date(2025, 12, 31)
        self.set_cash(100000)
        self.add_equity("SPY", Resolution.DAILY)
        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe(self.select)
        self.stats = {}         # year -> counters
        self.under5 = {}           # year -> identifiers of sub-$5 stocks
        self.everything = {}          # year -> all identifiers
        self.tickers_ = {}       # year -> tickers (check of known delisted ones)
        self.handled = set()

    def select(self, fundamentals):
        # One sample every January is enough for the test
        y = self.time.year
        if self.time.month != 1 or y in self.handled:
            return Universe.UNCHANGED
        self.handled.add(y)
        t = {"everything": 0, "under5": 0, "under1": 0, "fundamentals": 0, "fcf": 0, "pb": 0}
        under5, everything, tickers = set(), set(), set()
        for f in fundamentals:
            t["everything"] += 1
            everything.add(f.symbol)
            tickers.add(f.symbol.value)
            if 0 < f.price < 5 and f.dollar_volume > 50000:
                t["under5"] += 1
                under5.add(f.symbol)
                if f.price < 1:
                    t["under1"] += 1
                if f.has_fundamental_data:
                    t["fundamentals"] += 1
                    vr = f.valuation_ratios
                    if vr.fcf_yield:
                        t["fcf"] += 1
                    if vr.pb_ratio and vr.pb_ratio > 0:
                        t["pb"] += 1
        self.stats[y] = t
        self.under5[y] = under5
        self.everything[y] = everything
        self.tickers_[y] = tickers
        return []

    def on_end_of_algorithm(self):
        self.log("PENNYSTOCK year | all | under$5 | under$1 | fundamentals | fcf | pb | gone within 2y")
        year_list = sorted(self.stats)
        for y in year_list:
            t = self.stats[y]
            later = [v for v in year_list if y < v <= y + 2]
            if later:
                visible = set().union(*(self.everything[v] for v in later))
                gone = sum(1 for s in self.under5[y] if s not in visible)
                kad = f"{gone} ({gone / max(1, t['under5']) * 100:.0f} %)"
            else:
                kad = "-"
            self.log(f"PENNYSTOCK {y} | {t['everything']} | {t['under5']} | {t['under1']} | {t['fundamentals']} | "
                     f"{t['fcf']} | {t['pb']} | {kad}")
        # Known later delistings: should be found before they were delisted
        known = [("LEH", 2008), ("BSC", 2008), ("GM", 2009), ("BBBY", 2023), ("SIVB", 2023), ("FRC", 2023)]
        for tk, y in known:
            found = tk in self.tickers_.get(y, set())
            self.log(f"PENNYSTOCK delisted {tk} in {y}: {'FOUND' if found else 'not found'}")
