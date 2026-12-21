# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Lessons from great investors: short attributed quotes and how each one shows in Pennystock Tool.

Used on the Fear & greed page (by index level), as the lesson of the day, on the Signals page and in the
Learning Centre. The quotes are short citations with attribution; the explanations are our own.
"""

import datetime as dt

INVESTORS = {
    "buffett": ("Warren Buffett", "1930–2026", "Led Berkshire Hathaway for decades; the best-known name in value investing."),
    "graham": ("Benjamin Graham", "1894–1976", "Father of value investing and Buffett's teacher; books The Intelligent Investor and Security Analysis."),
    "munger": ("Charlie Munger", "1924–2023", "Buffett's partner at Berkshire, known for his mental models."),
    "lynch": ("Peter Lynch", "b. 1944", "Ran the Fidelity Magellan fund 1977–1990, averaging about 29% a year."),
    "templeton": ("John Templeton", "1912–2008", "Pioneer of global investing and of buying against the tide."),
    "marks": ("Howard Marks", "b. 1946", "Founder of Oaktree Capital, known for his memos on risk and market cycles."),
    "fisher": ("Philip Fisher", "1907–2004", "Pioneer of growth investing; book Common Stocks and Uncommon Profits."),
    "klarman": ("Seth Klarman", "b. 1957", "Head of the Baupost Group; book Margin of Safety."),
    "soros": ("George Soros", "b. 1930", "Founder of the Quantum fund, known for large macro bets."),
    "jones": ("Paul Tudor Jones", "b. 1954", "Macro trader known for his risk management."),
    "seykota": ("Ed Seykota", "b. 1946", "Pioneer of trend following, interviewed in the book Market Wizards."),
    "bogle": ("John Bogle", "1929–2019", "Founder of Vanguard and father of the index fund."),
    "livermore": ("Jesse Livermore", "1877–1940", "The most famous speculator of the early 1900s; his life is told in Reminiscences of a Stock Operator."),
}

# key, who, quote, theme, how it shows in Pennystock Tool
QUOTES = [
    ("fearful", "buffett", "Be fearful when others are greedy, and greedy when others are fearful.",
     "fear",
     "The Tenbagger Screen does this systematically: it looks for stocks near their one-year low and below book value, the ones others fear. The Fear & greed index shows where the whole market is heading."),
    ("price_value", "buffett", "Price is what you pay; value is what you get.",
     "value",
     "P/B and FCF yield measure exactly this gap: how much property and cash flow the company has relative to what the market asks for it."),
    ("rule1", "buffett", "Rule No. 1: Never lose money. Rule No. 2: Never forget rule No. 1.",
     "risk",
     "Losses are certain in penny stocks, so the rule is followed through position size: no single stock should be so large that losing it sinks the whole portfolio."),
    ("impatient", "buffett", "The stock market is a device for transferring money from the impatient to the patient.",
     "patience",
     "In the 25-year test of the Tenbagger Screen, returns were measured 2–5 years later. The first weeks and months are largely chance."),
    ("swimming", "buffett", "Only when the tide goes out do you discover who's been swimming naked.",
     "greed",
     "In a rising market weak companies rise too. Debt, dilution and going concern warnings show only when the market turns. The risk sections of the company page are worth reading when the price is rising, too."),
    ("not_knowing", "buffett", "Risk comes from not knowing what you're doing.",
     "knowledge",
     "The Learning Centre is for this: ratios, dilution and the structure of a report are risk management."),
    ("wonderful", "buffett", "It's far better to buy a wonderful company at a fair price than a fair company at a wonderful price.",
     "value",
     "The Tenbagger Screen buys cheap but requires positive cash flow: a cheap company without it is often cheap for a reason. The industry comparison shows whether a company is good or merely cheap."),
    ("voting", "graham", "In the short run, the market is a voting machine but in the long run, it is a weighing machine.",
     "patience",
     "A signal's first weeks tell what the market likes right now. Its years tell what the company really earns."),
    ("himself", "graham", "The investor's chief problem—and even his worst enemy—is likely to be himself.",
     "fear",
     "Frozen rules protect from this: the rules are not changed because of a feeling or a few bad weeks."),
    ("margin", "graham", "To distill the secret of sound investment into three words, we venture the motto, MARGIN OF SAFETY.",
     "value",
     "P/B below 1 is a margin of safety: if the company's property is worth more than its market price, a misjudgement costs less."),
    ("waiting", "munger", "The big money is not in the buying and the selling, but in the waiting.",
     "patience",
     "The sell ladder of rule E (2×, 4×, 8×, 16×, 32×) is built for waiting: winners are allowed to grow."),
    ("invert", "munger", "Invert, always invert.",
     "knowledge",
     "Ask before buying: why could this stock go to zero? Dilution, debt and the warning signs of bankruptcy are ready answers."),
    ("know_own", "lynch", "Know what you own, and know why you own it.",
     "knowledge",
     "Watchlist labels and the AI analysis on the company page help record why a stock is in the portfolio."),
    ("corrections", "lynch", "Far more money has been lost by investors preparing for corrections, or trying to anticipate corrections, than has been lost in corrections themselves.",
     "fear",
     "The Fear & greed index is not a timing button. It tells the mood, not when the market will turn."),
    ("six_of_ten", "lynch", "In this business, if you're good, you're right six times out of ten.",
     "risk",
     "In the 25-year test the return came from a few big winners. Many signals lose money, and that is part of it."),
    ("not_scared", "lynch", "The real key to making money in stocks is not to get scared out of them.",
     "fear",
     "Rule E has no stop, because in testing a stop often sold penny stocks just before they rose."),
    ("pessimism", "templeton", "Bull markets are born on pessimism, grow on skepticism, mature on optimism, and die on euphoria.",
     "greed",
     "The scale of the index describes this arc: extreme fear is pessimism, extreme greed is euphoria."),
    ("different", "templeton", "The four most dangerous words in investing are: 'this time it's different.'",
     "greed",
     "That is why Pennystock Tool relies on a 25-year test and not on the story of the moment."),
    ("max_pessimism", "templeton", "The time of maximum pessimism is the best time to buy, and the time of maximum optimism is the best time to sell.",
     "fear",
     "Pennystock Tool's crash state is the tested version of this: when the penny market has fallen over 25% in a year, Tenbagger Screen signals have historically done best."),
    ("too_early", "marks", "Being too far ahead of your time is indistinguishable from being wrong.",
     "patience",
     "A cheap stock can stay cheap for long. The Tenbagger Screen therefore follows a signal for years and does not expect a quick reward."),
    ("prepare", "marks", "You can't predict. You can prepare.",
     "risk",
     "Preparing means spreading over many signals and keeping some cash for when fear is greatest."),
    ("price_everything", "fisher", "The stock market is filled with individuals who know the price of everything, but the value of nothing.",
     "value",
     "The chart tells the price; the financial statements tell the value. Pennystock Tool shows both, but the signal comes from the statements."),
    ("contrarian", "klarman", "Value investing is at its core the marriage of a contrarian streak and a calculator.",
     "value",
     "The Tenbagger Screen is both: the conditions are calculated from figures, and they find stocks others have given up on."),
    ("right_wrong", "soros", "It's not whether you're right or wrong that's important, but how much money you make when you're right and how much you lose when you're wrong.",
     "risk",
     "This is the core of a high-risk strategy: the loss is limited to the amount invested, but the win can be many times larger. The ladder of rule E from 2× to 32× is built for this asymmetry."),
    ("protect", "jones", "Don't focus on making money; focus on protecting what you have.",
     "risk",
     "With little capital, protecting means small positions and many signals, not putting everything in one stock."),
    ("losers_average", "jones", "Losers average losers.",
     "losses",
     "Buying more of a falling stock only because it is cheaper adds risk. The Tenbagger Screen buys once per signal and does not add on the way down."),
    ("cutting_losses", "seykota", "The elements of good trading are: (1) cutting losses, (2) cutting losses, and (3) cutting losses.",
     "losses",
     "For a trader a stop is the way to cut losses. In testing a stop weakened the Tenbagger Screen, because penny stocks swing a lot. Losses are therefore limited by position size, not by a stop."),
    ("haystack", "bogle", "Don't look for the needle in the haystack. Just buy the haystack!",
     "risk",
     "A counterweight to a high-risk strategy: if you do not want to look for needles, an index fund is the cheapest way to get the market return. The IWM comparison on the Signals page tells whether the screen beats it."),
    ("sitting", "livermore", "It never was my thinking that made the big money for me. It always was my sitting.",
     "patience",
     "From the book Reminiscences of a Stock Operator. The same idea as Munger's: holding a winner is harder than finding one."),
]

THEMES = {
    "fear": "Fear and buying against the tide",
    "greed": "Greed and bubbles",
    "value": "Value and margin of safety",
    "patience": "Patience",
    "risk": "Risk and position size",
    "losses": "Losses",
    "knowledge": "Know what you own",
}

# Quote on the Fear & greed page by index level
BY_LEVEL = {
    "extreme_fear": ["max_pessimism", "fearful", "not_scared"],
    "fear": ["fearful", "corrections", "himself"],
    "neutral": ["voting", "impatient", "price_value"],
    "greed": ["swimming", "different", "pessimism"],
    "extreme_greed": ["pessimism", "different", "swimming"],
}


def _q(key: str) -> dict:
    for k, who, text, theme, lesson in QUOTES:
        if k == key:
            name, years, _bio = INVESTORS[who]
            return {"key": k, "who": name, "years": years, "text": text, "theme": theme,
                    "theme_name": THEMES[theme], "lesson": lesson}
    raise KeyError(key)


def for_level(level_key: str, day: dt.date = None) -> dict:
    """A quote that fits the index level; changes daily within the same level."""
    keys = BY_LEVEL.get(level_key) or BY_LEVEL["neutral"]
    day = day or dt.date.today()
    return _q(keys[day.toordinal() % len(keys)])


def of_day(day: dt.date = None, theme: str = None) -> dict:
    """Lesson of the day (same for the whole day), optionally from one theme."""
    keys = [q[0] for q in QUOTES if theme is None or q[3] == theme]
    day = day or dt.date.today()
    return _q(keys[day.toordinal() % len(keys)])


def all_by_theme() -> list:
    out = []
    for theme, name in THEMES.items():
        out.append({"theme": theme, "name": name, "quotes": [_q(q[0]) for q in QUOTES if q[3] == theme]})
    return out
