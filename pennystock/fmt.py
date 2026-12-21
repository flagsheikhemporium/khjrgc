# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Number formatting: 45,000 · $45,000 · $1.2M · $3.4B"""

NBSP = " "  # narrow no-break space (used between values that must not wrap)


def num(value) -> str:
    if value is None:
        return "–"
    return f"{int(round(value)):,}"


def usd(value) -> str:
    """Money: whole dollars below one million, then M and B."""
    if value is None:
        return "–"
    v = float(value)
    a = abs(v)
    if a >= 1_000_000_000:
        return f"{'-' if v < 0 else ''}${a / 1_000_000_000:.1f}B"
    if a >= 1_000_000:
        return f"{'-' if v < 0 else ''}${a / 1_000_000:.1f}M"
    return f"{'-' if v < 0 else ''}${num(a)}"


# Sanity limit for insider trades: anything larger is practically always a filing error
MAX_TRADE_VALUE = 50_000_000
MAX_PRICE = 1_000
