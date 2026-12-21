"""SEC Form 4: insider trades in tracked companies."""

import re
import xml.etree.ElementTree as ET

from .. import config
from ..db import db
from ..fetch import FetchError, get_text

ARCHIVE = "https://www.sec.gov/Archives/"
_DOC_RE = re.compile(r"<ownershipDocument>.*?</ownershipDocument>", re.DOTALL)

# Values of the parsed column. FETCH_FAILED is temporary: returned to the queue at the end of the run.
PARSED_OK, NOT_FOUND, NO_XML, BAD_XML, FETCH_FAILED = 1, 2, 3, 4, 5
MAX_CONSECUTIVE_ERRORS = 25


def _text(el, path):
    node = el.find(path)
    if node is None or node.text is None:
        return None
    value = node.text.strip()
    return value or None


def _num(value):
    if value is None:
        return None
    try:
        return float(value.replace(",", ""))
    except ValueError:
        return None


def _flag(value) -> int:
    return 1 if (value or "").strip().lower() in ("1", "true") else 0


def parse_ownership_xml(xml: str):
    """Returns (issuer_cik, [trade, ...])."""
    root = ET.fromstring(xml)
    issuer_cik = int(_text(root, "issuer/issuerCik") or 0)
    # The company's own ticker at filing time: links later delisted companies to their prices too
    issuer_ticker = (_text(root, "issuer/issuerTradingSymbol") or "").upper().strip()[:12] or None

    owners = root.findall("reportingOwner")
    names, owner_cik = [], None
    is_director = is_officer = is_ten = 0
    title = None
    for ro in owners:
        name = _text(ro, "reportingOwnerId/rptOwnerName")
        if name:
            names.append(name)
        if owner_cik is None:
            cik = _text(ro, "reportingOwnerId/rptOwnerCik")
            owner_cik = int(cik) if cik and cik.isdigit() else None
        rel = "reportingOwnerRelationship/"
        is_director |= _flag(_text(ro, rel + "isDirector"))
        is_officer |= _flag(_text(ro, rel + "isOfficer"))
        is_ten |= _flag(_text(ro, rel + "isTenPercentOwner"))
        title = title or _text(ro, rel + "officerTitle")

    trades = []
    for tx in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        trades.append({
            "issuer_ticker": issuer_ticker,
            "owner_cik": owner_cik,
            "owner_name": " / ".join(names)[:300] if names else None,
            "is_director": is_director,
            "is_officer": is_officer,
            "is_ten_pct": is_ten,
            "officer_title": title,
            "security_title": _text(tx, "securityTitle/value"),
            "tx_date": (_text(tx, "transactionDate/value") or "")[:10] or None,
            "tx_code": _text(tx, "transactionCoding/transactionCode"),
            "shares": _num(_text(tx, "transactionAmounts/transactionShares/value")),
            "price": _num(_text(tx, "transactionAmounts/transactionPricePerShare/value")),
            "acq_disp": _text(tx, "transactionAmounts/transactionAcquiredDisposedCode/value"),
            "shares_after": _num(_text(tx, "postTransactionAmounts/sharesOwnedFollowingTransaction/value")),
        })
    return issuer_cik, trades


def _pending(limit: int) -> list:
    """Unprocessed Form 4 filings that have not been excluded.

    Only companies that are listed today and priced at or above the tracking
    limit (e.g. $5) are excluded. All others are fetched, including companies
    delisted later. Otherwise the history would suffer from survivorship bias.
    """
    with db() as conn:
        return conn.execute(
            """
            SELECT f.accession, f.path, f.filed FROM filings f
            WHERE f.form IN ('4', '4/A') AND f.parsed = 0
              AND NOT EXISTS (
                SELECT 1 FROM filing_parties p
                JOIN securities s ON s.cik = p.cik
                WHERE p.accession = f.accession AND s.active = 1
                  AND s.last_close IS NOT NULL AND s.last_close >= ?
              )
            ORDER BY f.filed DESC
            LIMIT ?
            """,
            (config.SCOPE_MAX_PRICE, limit),
        ).fetchall()


def _mark(accession: str, status: int) -> None:
    with db() as conn:
        conn.execute("UPDATE filings SET parsed = ? WHERE accession = ?", (status, accession))


def collect(limit: int = 3000):
    try:
        return _collect(limit)
    finally:
        # Filings with a fetch error return to the queue for the next run
        with db() as conn:
            conn.execute("UPDATE filings SET parsed = 0 WHERE parsed = ?", (FETCH_FAILED,))


def _collect(limit: int):
    total_trades = done = errors = consecutive = 0
    last_error = ""
    batch_size = min(limit, 2000)
    while done < limit:
        batch = _pending(min(batch_size, limit - done))
        if not batch:
            break
        for row in batch:
            accession, path, filed = row["accession"], row["path"], row["filed"]
            done += 1
            try:
                text = get_text(ARCHIVE + path)
            except FetchError as e:
                # A single SEC server error is skipped; the filing is retried in the next run
                errors += 1
                consecutive += 1
                last_error = str(e)
                _mark(accession, FETCH_FAILED)
                if consecutive >= MAX_CONSECUTIVE_ERRORS:
                    raise FetchError(f"{consecutive} consecutive fetch errors, SEC is not responding: {last_error}") from None
                continue
            consecutive = 0
            if text is None:
                _mark(accession, NOT_FOUND)
                continue
            match = _DOC_RE.search(text)
            if not match:
                _mark(accession, NO_XML)
                continue
            try:
                issuer_cik, trades = parse_ownership_xml(match.group(0))
            except (ET.ParseError, ValueError):
                _mark(accession, BAD_XML)
                continue
            with db() as conn:
                conn.execute("BEGIN")
                conn.execute("DELETE FROM insider_trades WHERE accession = ?", (accession,))
                for seq, t in enumerate(trades):
                    conn.execute(
                        "INSERT INTO insider_trades (accession, seq, issuer_cik, issuer_ticker, owner_cik, "
                        "owner_name, is_director, is_officer, is_ten_pct, officer_title, security_title, "
                        "tx_date, tx_code, shares, price, acq_disp, shares_after, filed) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (accession, seq, issuer_cik, t["issuer_ticker"], t["owner_cik"], t["owner_name"],
                         t["is_director"], t["is_officer"], t["is_ten_pct"], t["officer_title"],
                         t["security_title"], t["tx_date"], t["tx_code"], t["shares"], t["price"],
                         t["acq_disp"], t["shares_after"], filed),
                    )
                conn.execute("UPDATE filings SET parsed = ? WHERE accession = ?", (PARSED_OK, accession))
                conn.execute("COMMIT")
            total_trades += len(trades)
            if done % 200 == 0:
                print(f"  ... {done} Form 4 filings processed, {total_trades} trades", flush=True)
    message = f"{done} Form 4 filings processed"
    if errors:
        message += f", {errors} skipped because of a fetch error (retried in the next run)"
    return total_trades, message
