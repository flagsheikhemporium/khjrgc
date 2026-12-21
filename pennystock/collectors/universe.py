"""Stock universe: all stocks on Nasdaq, NYSE and NYSE American + CIK identifiers."""

import re
import time

from ..db import db
from ..fetch import get_json, get_text

# Nasdaq Trader blocks automated HTTPS requests (503), but the same files are freely available over FTP
NASDAQ_LISTED = "ftp://ftp.nasdaqtrader.com/symboldirectory/nasdaqlisted.txt"
OTHER_LISTED = "ftp://ftp.nasdaqtrader.com/symboldirectory/otherlisted.txt"
SEC_TICKERS = "https://www.sec.gov/files/company_tickers_exchange.json"

OTHER_EXCHANGES = {"N": "NYSE", "A": "NYSE American", "P": "NYSE Arca", "Z": "Cboe BZX", "V": "IEX"}
COMMON_EXCHANGES = {"NASDAQ", "NYSE", "NYSE American"}
NOT_COMMON = re.compile(
    r"\b(warrants?|units?|rights?|preferred|notes?|debentures?|bonds?|trust preferred|"
    r"depositary shares? representing|subordinated|perpetual)\b|%",
    re.IGNORECASE,
)


def _parse_pipe_file(text: str) -> list:
    lines = [line for line in text.splitlines() if line.strip()]
    header = lines[0].split("|")
    rows = []
    for line in lines[1:]:
        if line.startswith("File Creation Time"):
            continue
        parts = line.split("|")
        if len(parts) == len(header):
            rows.append(dict(zip(header, parts)))
    return rows


def collect():
    t = int(time.time())
    nasdaq = _parse_pipe_file(get_text(NASDAQ_LISTED) or "")
    other = _parse_pipe_file(get_text(OTHER_LISTED) or "")

    securities = []
    for r in nasdaq:
        securities.append((r["Symbol"].strip(), r["Security Name"].strip(), "NASDAQ",
                           r.get("ETF") == "Y", r.get("Test Issue") == "Y", r.get("Financial Status", "").strip()))
    for r in other:
        exchange = OTHER_EXCHANGES.get(r.get("Exchange", ""), r.get("Exchange", ""))
        securities.append((r["ACT Symbol"].strip(), r["Security Name"].strip(), exchange,
                           r.get("ETF") == "Y", r.get("Test Issue") == "Y", ""))
    if len(securities) < 3000:
        raise ValueError(f"suspiciously few stocks ({len(securities)}), not updating")

    sec = get_json(SEC_TICKERS)
    fields = {name: i for i, name in enumerate(sec["fields"])}
    ticker_to_cik = {}
    companies = {}
    for row in sec["data"]:
        cik = int(row[fields["cik"]])
        ticker = str(row[fields["ticker"]]).upper()
        ticker_to_cik.setdefault(ticker, cik)
        companies.setdefault(cik, row[fields["name"]])

    common = with_cik = 0
    with db() as conn:
        conn.execute("BEGIN")
        conn.executemany(
            "INSERT INTO companies (cik, name, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(cik) DO UPDATE SET name = excluded.name, updated_at = excluded.updated_at",
            [(cik, name, t) for cik, name in companies.items()],
        )
        for ticker, name, exchange, is_etf, is_test, fin_status in securities:
            if not ticker:
                continue
            cik = ticker_to_cik.get(ticker) or ticker_to_cik.get(ticker.replace(".", "-"))
            is_common = int(exchange in COMMON_EXCHANGES and not is_etf and not is_test
                            and not NOT_COMMON.search(name))
            common += is_common
            with_cik += 1 if cik else 0
            conn.execute(
                "INSERT INTO securities (ticker, name, exchange, is_etf, is_test, is_common, financial_status, "
                "cik, active, first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?) "
                "ON CONFLICT(ticker) DO UPDATE SET name = excluded.name, exchange = excluded.exchange, "
                "is_etf = excluded.is_etf, is_test = excluded.is_test, is_common = excluded.is_common, "
                "financial_status = excluded.financial_status, cik = excluded.cik, active = 1, "
                "last_seen = excluded.last_seen",
                (ticker, name, exchange, int(is_etf), int(is_test), is_common, fin_status, cik, t, t),
            )
        conn.execute("UPDATE securities SET active = 0 WHERE last_seen < ?", (t,))
        conn.execute("COMMIT")
    return len(securities), f"{common} common stocks, {with_cik} with a CIK"
