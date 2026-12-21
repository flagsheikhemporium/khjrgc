# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Ownership filings from the SEC: who owns over 5% and which insiders plan to sell.

  * SCHEDULE 13D  active owner above 5% (may try to influence the company), filed within days
  * SCHEDULE 13G  passive owner above 5% (e.g. a fund)
  * 144           notice by an insider or large owner of a PLANNED sale

Filings are recognised from the daily SEC index (filings + filing_parties: both the filer and the
subject company). Since December 2024 13D/13G, and since 2023 Form 144, are structured XML files
from which ownership share, share count and filer name are read. For older ones only the filer is stored.
EXTRA INFORMATION, does not affect signals.
"""

import datetime as dt
import xml.etree.ElementTree as ET

from ..db import db
from ..fetch import FetchError, get

FORMS = {
    "SCHEDULE 13D": "13D", "SCHEDULE 13D/A": "13D", "SC 13D": "13D", "SC 13D/A": "13D",
    "SCHEDULE 13G": "13G", "SCHEDULE 13G/A": "13G", "SC 13G": "13G", "SC 13G/A": "13G",
    "144": "144", "144/A": "144",
}
DOC_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/primary_doc.xml"
DAYS_BACK = {"13D": 730, "13G": 730, "144": 365}


def _strip(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(root, *names):
    """First element whose name (without namespace) is one of those given."""
    want = set(names)
    for el in root.iter():
        if _strip(el.tag) in want and el.text and el.text.strip():
            return el.text.strip()
    return None


def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _date(v):
    """MM/DD/YYYY -> YYYY-MM-DD"""
    if not v:
        return None
    try:
        return dt.datetime.strptime(v.strip()[:10], "%m/%d/%Y").date().isoformat()
    except ValueError:
        return v[:10]


def parse_doc(kind: str, xml_bytes: bytes) -> dict:
    """Reads a 13D, 13G or 144 XML. With several reporting persons the largest share is used."""
    root = ET.fromstring(xml_bytes)
    if kind == "144":
        return {
            "filer": _find(root, "nameOfPersonForWhoseAccountTheSecuritiesAreToBeSold"),
            "relation": ", ".join(el.text.strip() for el in root.iter()
                                  if _strip(el.tag) == "relationshipToIssuer" and el.text) or None,
            "shares": _num(_find(root, "noOfUnitsSold")),
            "value": _num(_find(root, "aggregateMarketValue")),
            "event_date": _date(_find(root, "approxSaleDate")),
            "pct": None, "purpose": None,
        }
    best = None
    for el in root.iter():
        if _strip(el.tag) not in ("reportingPersonInfo", "coverPageHeaderReportingPersonDetails"):
            continue
        name = _find(el, "reportingPersonName")
        pct = _num(_find(el, "percentOfClass", "classPercent"))
        shares = _num(_find(el, "aggregateAmountOwned", "reportingPersonBeneficiallyOwnedAggregateNumberOfShares"))
        if best is None or (pct or 0) > (best["pct"] or 0):
            best = {"filer": name, "pct": pct, "shares": shares}
    best = best or {"filer": None, "pct": None, "shares": None}
    purpose = _find(root, "transactionPurpose") if kind == "13D" else None
    return {**best, "value": None, "relation": None,
            "event_date": _date(_find(root, "dateOfEvent", "eventDateRequiresFilingThisStatement")),
            "purpose": (purpose or "")[:700] or None}


def _scope(conn) -> list:
    """Stocks under $5 and all signal and watchlist companies (large companies are not fetched needlessly)."""
    from .. import config
    rows = conn.execute(
        """
        SELECT cik FROM securities WHERE active = 1 AND is_common = 1 AND cik IS NOT NULL
          AND last_close IS NOT NULL AND last_close < ?
        UNION SELECT cik FROM signals UNION SELECT cik FROM watchlist
        """, (config.SCOPE_MAX_PRICE,)).fetchall()
    return [r[0] for r in rows if r[0]]


def collect(limit: int = 3000):
    """New 13D/13G/144 filings of tracked companies. Fetches the XML of new filings only."""
    today = dt.date.today()
    with db() as conn:
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS t_scope (cik INTEGER PRIMARY KEY)")
        conn.execute("DELETE FROM t_scope")
        conn.executemany("INSERT OR IGNORE INTO t_scope VALUES (?)", [(c,) for c in _scope(conn)])
        since = (today - dt.timedelta(days=max(DAYS_BACK.values()))).isoformat()
        marks = ",".join("?" * len(FORMS))
        rows = conn.execute(
            f"""
            SELECT f.accession, f.form, f.filed, p.cik,
                   (SELECT o.company FROM filing_parties o WHERE o.accession = f.accession AND o.cik != p.cik
                    ORDER BY o.cik LIMIT 1) AS other
            FROM filings f
            JOIN filing_parties p ON p.accession = f.accession
            JOIN t_scope s ON s.cik = p.cik
            WHERE f.form IN ({marks}) AND f.filed >= ?
              AND NOT EXISTS (SELECT 1 FROM holder_filings h WHERE h.accession = f.accession)
            ORDER BY f.filed DESC
            """, (*FORMS, since)).fetchall()
    # The same filing can match two tracked companies (filer and subject): the subject is the one it concerns.
    # In 13D/G and 144 the subject is almost always the other party; confirmed from the XML when available.
    seen, saved, fetched, errors = set(), 0, 0, 0
    for acc, form, filed, cik, other in rows:
        if acc in seen:
            continue
        kind = FORMS[form]
        if filed < (today - dt.timedelta(days=DAYS_BACK[kind])).isoformat():
            continue
        seen.add(acc)
        info = {"filer": other, "shares": None, "pct": None, "value": None, "event_date": None,
                "relation": None, "purpose": None}
        parsed, issuer = 2, cik   # 2 = no XML form (old filing), filer name only
        if form.startswith("SCHEDULE") or kind == "144":
            if fetched >= limit:
                continue   # the rest in the next run
            try:
                data = get(DOC_URL.format(cik=cik, acc=acc.replace("-", "")), max_bytes=5_000_000)
                fetched += 1
                if data:
                    root_info = parse_doc(kind, data)
                    issuer_cik = _issuer_cik(data)
                    if issuer_cik:
                        issuer = issuer_cik
                    info.update({k: v for k, v in root_info.items() if v is not None})
                    parsed = 1
            except FetchError:
                errors += 1
                continue   # network error: retried in the next run
            except ET.ParseError:
                errors += 1
                parsed = 3   # broken XML: stored by name, not retried
        with db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO holder_filings (accession, cik, kind, form, filed, filer, shares, pct, value, "
                "event_date, relation, purpose, parsed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (acc, issuer, kind, form, filed, info["filer"], info["shares"], info["pct"], info["value"],
                 info["event_date"], info["relation"], info["purpose"], parsed))
        saved += 1
    return saved, f"{saved} ownership filings stored ({fetched} XML files fetched, {errors} errors)"


def _issuer_cik(xml_bytes: bytes):
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    v = _find(root, "issuerCIK", "issuerCik")
    try:
        return int(v) if v else None
    except ValueError:
        return None
