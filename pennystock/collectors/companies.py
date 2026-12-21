"""Company-level SEC data for tracked companies.

1. submissions  -> basic company data and filings with 8-K items (3.01, 3.02, 5.03 ...)
2. companyfacts -> financial figures (XBRL): share count, cash, cash flow, revenue ...

Fetched only when the company has a new filing since the previous fetch.
"""

import datetime as dt

from .. import config
from ..db import db
from ..fetch import FetchError, get_json

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

PERIODIC_FORMS = ("10-K", "10-Q", "10-K/A", "10-Q/A", "20-F", "20-F/A", "40-F", "10-KT")
KEEP_FACT_FORMS = ("10-K", "10-Q", "10-K/A", "10-Q/A", "20-F", "20-F/A", "40-F", "10-KT", "10-QT")
YEARS_KEPT = 4

# Concept -> source tags in order of preference (taxonomy, tag, unit)
CONCEPTS = {
    "shares_dei": [("dei", "EntityCommonStockSharesOutstanding", "shares")],
    "shares_bs": [("us-gaap", "CommonStockSharesOutstanding", "shares")],
    # Fallback when the share count is reported only per class (e.g. A and B shares): average of the period
    "shares_wavg": [("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic", "shares"),
                    ("ifrs-full", "WeightedAverageShares", "shares")],
    "cash": [("us-gaap", "CashAndCashEquivalentsAtCarryingValue", "USD"),
             ("us-gaap", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "USD"),
             ("us-gaap", "Cash", "USD"),
             ("ifrs-full", "CashAndCashEquivalents", "USD")],
    "op_cf": [("us-gaap", "NetCashProvidedByUsedInOperatingActivities", "USD"),
              ("us-gaap", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations", "USD"),
              ("ifrs-full", "CashFlowsFromUsedInOperatingActivities", "USD")],
    # Capex: free cash flow = operating cash flow - capex
    "capex": [("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment", "USD"),
              ("us-gaap", "PaymentsToAcquireProductiveAssets", "USD"),
              ("us-gaap", "PaymentsForCapitalImprovements", "USD"),
              ("us-gaap", "PaymentsToAcquireOtherPropertyPlantAndEquipment", "USD"),
              ("ifrs-full", "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities", "USD"),
              ("ifrs-full", "PurchaseOfPropertyPlantAndEquipment", "USD")],
    # Capitalized software and intangibles: Morningstar (the study data) deducts these too
    "capex_sw": [("us-gaap", "PaymentsToDevelopSoftware", "USD"),
                 ("us-gaap", "PaymentsForSoftware", "USD"),
                 ("us-gaap", "PaymentsToAcquireIntangibleAssets", "USD"),
                 ("ifrs-full", "PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities", "USD")],
    "revenue": [("us-gaap", "Revenues", "USD"),
                ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax", "USD"),
                ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax", "USD"),
                ("us-gaap", "SalesRevenueNet", "USD"),
                ("ifrs-full", "Revenue", "USD")],
    "net_income": [("us-gaap", "NetIncomeLoss", "USD"), ("us-gaap", "ProfitLoss", "USD"),
                   ("ifrs-full", "ProfitLoss", "USD")],
    "gross_profit": [("us-gaap", "GrossProfit", "USD"), ("ifrs-full", "GrossProfit", "USD")],
    "assets": [("us-gaap", "Assets", "USD"), ("ifrs-full", "Assets", "USD")],
    "assets_current": [("us-gaap", "AssetsCurrent", "USD"), ("ifrs-full", "CurrentAssets", "USD")],
    "liabilities": [("us-gaap", "Liabilities", "USD"), ("ifrs-full", "Liabilities", "USD")],
    "liabilities_current": [("us-gaap", "LiabilitiesCurrent", "USD"), ("ifrs-full", "CurrentLiabilities", "USD")],
    "long_term_debt": [("us-gaap", "LongTermDebtNoncurrent", "USD"), ("us-gaap", "LongTermDebt", "USD")],
    "equity": [("us-gaap", "StockholdersEquity", "USD"),
               ("ifrs-full", "EquityAttributableToOwnersOfParent", "USD")],
    # Fallback: equity including non-controlling interests (e.g. Up-C structures that lack StockholdersEquity)
    "equity_nci": [("us-gaap", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "USD"),
                   ("ifrs-full", "Equity", "USD")],
    "public_float": [("dei", "EntityPublicFloat", "USD")],
    # Altman Z'' bankruptcy score (study 16): retained earnings and operating income
    "retained_earnings": [("us-gaap", "RetainedEarningsAccumulatedDeficit", "USD"),
                          ("ifrs-full", "RetainedEarnings", "USD")],
    "op_income": [("us-gaap", "OperatingIncomeLoss", "USD"),
                  ("ifrs-full", "ProfitLossFromOperatingActivities", "USD")],
}


def tracked_ciks(conn) -> list:
    """Tracked companies: listed companies under the price limit + all with insider trades."""
    rows = conn.execute(
        """
        SELECT cik FROM securities
        WHERE active = 1 AND is_common = 1 AND cik IS NOT NULL
          AND last_close IS NOT NULL AND last_close < ?
        UNION
        SELECT DISTINCT issuer_cik FROM insider_trades WHERE issuer_cik > 0
        """,
        (config.SCOPE_MAX_PRICE,),
    ).fetchall()
    return [r[0] for r in rows]


def _stale(conn, ciks: list) -> list:
    """Returns [(cik, needs_submissions, needs_facts)]."""
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS t_cik (cik INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM t_cik")
    conn.executemany("INSERT OR IGNORE INTO t_cik VALUES (?)", [(c,) for c in ciks])
    placeholders = ",".join("?" * len(PERIODIC_FORMS))
    last = {
        r["cik"]: (r["last_any"], r["last_periodic"])
        for r in conn.execute(
            f"""
            SELECT p.cik, MAX(f.filed) AS last_any,
                   MAX(CASE WHEN f.form IN ({placeholders}) THEN f.filed END) AS last_periodic
            FROM t_cik t JOIN filing_parties p ON p.cik = t.cik JOIN filings f ON f.accession = p.accession
            GROUP BY p.cik
            """,
            PERIODIC_FORMS,
        )
    }
    info = {r["cik"]: (r["subs_fetched"], r["facts_fetched"])
            for r in conn.execute("SELECT c.cik, c.subs_fetched, c.facts_fetched FROM company_info c JOIN t_cik t ON t.cik = c.cik")}
    out = []
    for cik in ciks:
        subs_f, facts_f = info.get(cik, (None, None))
        last_any, last_periodic = last.get(cik, (None, None))
        need_subs = subs_f is None or (last_any is not None and last_any >= subs_f)
        need_facts = facts_f is None or (last_periodic is not None and last_periodic >= facts_f)
        if need_subs or need_facts:
            out.append((cik, need_subs, need_facts))
    return out


def _save_submissions(cik: int, data: dict) -> int:
    today = dt.date.today().isoformat()
    cutoff = (dt.date.today() - dt.timedelta(days=365 * YEARS_KEPT)).isoformat()
    recent = data.get("filings", {}).get("recent", {})
    acc = recent.get("accessionNumber", [])
    rows = []
    for i, accession in enumerate(acc):
        filed = (recent.get("filingDate") or [""] * len(acc))[i]
        if not filed or filed < cutoff:
            continue
        def col(name):
            values = recent.get(name) or []
            return values[i] if i < len(values) else None
        rows.append((accession, cik, col("form") or "", filed, col("reportDate") or None,
                     col("items") or None, col("primaryDocument") or None))
    biz = ((data.get("addresses") or {}).get("business") or {})
    address = ", ".join(x for x in [
        " ".join(p for p in [biz.get("street1"), biz.get("street2")] if p),
        " ".join(p for p in [biz.get("city"), biz.get("stateOrCountry"), biz.get("zipCode")] if p),
        biz.get("country") if biz.get("country") and biz.get("country") != "US" else None,
    ] if x) or None
    former = "; ".join(f"{f.get('name')} ({(f.get('to') or '')[:4]})" for f in (data.get("formerNames") or [])
                       if f.get("name"))[:500] or None
    website = (data.get("website") or data.get("investorWebsite") or "").strip() or None
    with db() as conn:
        conn.execute("BEGIN")
        conn.execute(
            "INSERT INTO company_info (cik, name, sic, sic_desc, state, fiscal_year_end, category, entity_type, "
            "tickers, exchanges, subs_fetched, website, phone, address, former_names) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(cik) DO UPDATE SET name = excluded.name, sic = excluded.sic, sic_desc = excluded.sic_desc, "
            "state = excluded.state, fiscal_year_end = excluded.fiscal_year_end, category = excluded.category, "
            "entity_type = excluded.entity_type, tickers = excluded.tickers, exchanges = excluded.exchanges, "
            "subs_fetched = excluded.subs_fetched, website = excluded.website, phone = excluded.phone, "
            "address = excluded.address, former_names = excluded.former_names",
            (cik, data.get("name"), data.get("sic"), data.get("sicDescription"),
             data.get("stateOfIncorporation"), data.get("fiscalYearEnd"), data.get("category"),
             data.get("entityType"), ",".join(data.get("tickers") or []),
             ",".join(e for e in (data.get("exchanges") or []) if e), today,
             website, (data.get("phone") or None), address, former),
        )
        conn.executemany(
            "INSERT OR REPLACE INTO sub_filings (accession, cik, form, filed, report_date, items, primary_doc) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.execute("COMMIT")
    return len(rows)


def _save_facts(cik: int, data) -> int:
    today = dt.date.today().isoformat()
    cutoff = (dt.date.today() - dt.timedelta(days=365 * YEARS_KEPT)).isoformat()
    rows = []
    facts = (data or {}).get("facts", {})
    for concept, sources in CONCEPTS.items():
        for taxonomy, tag, unit in sources:
            entries = facts.get(taxonomy, {}).get(tag, {}).get("units", {}).get(unit, [])
            for e in entries:
                end, filed, form = e.get("end"), e.get("filed"), e.get("form") or ""
                if not end or not filed or end < cutoff or e.get("val") is None:
                    continue
                if not form.startswith(KEEP_FACT_FORMS):
                    continue
                rows.append((cik, concept, tag, e.get("start"), end, float(e["val"]), form,
                             e.get("fp"), filed, e.get("accn") or ""))
    with db() as conn:
        conn.execute("BEGIN")
        conn.execute("DELETE FROM facts WHERE cik = ?", (cik,))
        conn.executemany(
            "INSERT INTO facts (cik, concept, tag, start, end, val, form, fp, filed, accn) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.execute(
            "INSERT INTO company_info (cik, facts_fetched) VALUES (?, ?) "
            "ON CONFLICT(cik) DO UPDATE SET facts_fetched = excluded.facts_fetched",
            (cik, today),
        )
        conn.execute("COMMIT")
    return len(rows)


FACTS_VERSION = 4   # Raise when concepts are added to CONCEPTS: all financial data is then fetched again once


def collect(max_companies: int = 10**9):
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'facts_version'").fetchone()
        if int(row[0] if row else 1) < FACTS_VERSION:
            # New concepts (e.g. capex): mark everything to be fetched. If the run is interrupted,
            # the remaining ones stay in the queue and the next run continues from there.
            conn.execute("UPDATE company_info SET facts_fetched = NULL")
            conn.execute("INSERT INTO settings (key, value, updated) VALUES ('facts_version', ?, strftime('%s','now')) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated = excluded.updated",
                         (str(FACTS_VERSION),))
        ciks = tracked_ciks(conn)
        todo = _stale(conn, ciks)[:max_companies]
    subs_n = facts_n = fact_rows = errors = 0
    last_error = ""
    for i, (cik, need_subs, need_facts) in enumerate(todo, 1):
        try:
            if need_subs:
                data = get_json(SUBMISSIONS_URL.format(cik=cik))
                if data:
                    _save_submissions(cik, data)
                    subs_n += 1
            if need_facts:
                data = get_json(FACTS_URL.format(cik=cik), max_bytes=200_000_000)
                # 404 = the company has no XBRL data (e.g. old or foreign); mark as fetched
                fact_rows += _save_facts(cik, data)
                facts_n += 1
        except (FetchError, ValueError) as e:
            errors += 1
            last_error = str(e)
            if errors >= 50 and errors > i // 2:
                raise FetchError(f"too many errors ({errors}), latest: {last_error}") from None
        if i % 250 == 0:
            print(f"  ... {i}/{len(todo)} companies processed", flush=True)
    message = (f"{len(ciks)} tracked companies, updated {subs_n} filing lists and "
               f"{facts_n} financial data sets")
    if errors:
        message += f", {errors} errors (latest: {last_error[:120]})"
    return fact_rows, message
