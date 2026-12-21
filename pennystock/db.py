# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""SQLite database."""

import contextlib
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY,
    username        TEXT UNIQUE NOT NULL,
    password_hash   TEXT NOT NULL,
    totp_secret     TEXT NOT NULL,
    totp_last_step  INTEGER NOT NULL DEFAULT 0,
    failed_count    INTEGER NOT NULL DEFAULT 0,
    locked_until    INTEGER NOT NULL DEFAULT 0,
    created_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf_token  TEXT NOT NULL,
    created_at  INTEGER NOT NULL,
    last_seen   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS login_attempts (
    id        INTEGER PRIMARY KEY,
    ip        TEXT NOT NULL,
    username  TEXT,
    success   INTEGER NOT NULL,
    at        INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_login_attempts_ip_at ON login_attempts(ip, at);

CREATE TABLE IF NOT EXISTS audit_log (
    id      INTEGER PRIMARY KEY,
    at      INTEGER NOT NULL,
    event   TEXT NOT NULL,
    detail  TEXT
);

-- ===== Data =====

CREATE TABLE IF NOT EXISTS collector_runs (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    started   INTEGER NOT NULL,
    finished  INTEGER,
    ok        INTEGER NOT NULL DEFAULT 0,
    rows      INTEGER NOT NULL DEFAULT 0,
    message   TEXT
);
CREATE INDEX IF NOT EXISTS idx_collector_runs_name ON collector_runs(name, id);

CREATE TABLE IF NOT EXISTS companies (
    cik         INTEGER PRIMARY KEY,
    name        TEXT,
    updated_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS securities (
    ticker           TEXT PRIMARY KEY,
    name             TEXT,
    exchange         TEXT,
    is_etf           INTEGER NOT NULL DEFAULT 0,
    is_test          INTEGER NOT NULL DEFAULT 0,
    is_common        INTEGER NOT NULL DEFAULT 0,
    financial_status TEXT,
    cik              INTEGER,
    active           INTEGER NOT NULL DEFAULT 1,
    first_seen       INTEGER NOT NULL,
    last_seen        INTEGER NOT NULL,
    last_close       REAL,
    last_close_date  TEXT
);
CREATE INDEX IF NOT EXISTS idx_securities_cik ON securities(cik);

CREATE TABLE IF NOT EXISTS filings (
    accession  TEXT PRIMARY KEY,
    form       TEXT NOT NULL,
    filed      TEXT NOT NULL,
    path       TEXT NOT NULL,
    parsed     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_filings_form_filed ON filings(form, filed);
CREATE INDEX IF NOT EXISTS idx_filings_parsed ON filings(parsed, form);

CREATE TABLE IF NOT EXISTS filing_parties (
    accession  TEXT NOT NULL,
    cik        INTEGER NOT NULL,
    company    TEXT,
    PRIMARY KEY (accession, cik)
);
CREATE INDEX IF NOT EXISTS idx_filing_parties_cik ON filing_parties(cik);

CREATE TABLE IF NOT EXISTS index_days (
    day         TEXT PRIMARY KEY,
    rows        INTEGER NOT NULL,
    fetched_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS insider_trades (
    accession       TEXT NOT NULL,
    seq             INTEGER NOT NULL,
    issuer_cik      INTEGER NOT NULL,
    owner_cik       INTEGER,
    owner_name      TEXT,
    is_director     INTEGER NOT NULL DEFAULT 0,
    is_officer      INTEGER NOT NULL DEFAULT 0,
    is_ten_pct      INTEGER NOT NULL DEFAULT 0,
    officer_title   TEXT,
    security_title  TEXT,
    tx_date         TEXT,
    tx_code         TEXT,
    shares          REAL,
    price           REAL,
    acq_disp        TEXT,
    shares_after    REAL,
    filed           TEXT,
    PRIMARY KEY (accession, seq)
);
CREATE INDEX IF NOT EXISTS idx_insider_issuer_date ON insider_trades(issuer_cik, tx_date);
CREATE INDEX IF NOT EXISTS idx_insider_code_date ON insider_trades(tx_code, tx_date);

CREATE TABLE IF NOT EXISTS prices_daily (
    ticker  TEXT NOT NULL,
    date    TEXT NOT NULL,
    o REAL, h REAL, l REAL, c REAL, v REAL, vw REAL, n INTEGER,
    PRIMARY KEY (ticker, date)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_prices_date ON prices_daily(date);

CREATE TABLE IF NOT EXISTS price_days (
    day         TEXT PRIMARY KEY,
    rows        INTEGER NOT NULL,
    fetched_at  INTEGER NOT NULL
);

-- ===== Company data, financial statement figures and risk flags =====

CREATE TABLE IF NOT EXISTS company_info (
    cik              INTEGER PRIMARY KEY,
    name             TEXT,
    sic              TEXT,
    sic_desc         TEXT,
    state            TEXT,
    fiscal_year_end  TEXT,
    category         TEXT,
    entity_type      TEXT,
    tickers          TEXT,
    exchanges        TEXT,
    subs_fetched     TEXT,
    facts_fetched    TEXT
);

CREATE TABLE IF NOT EXISTS sub_filings (
    accession    TEXT PRIMARY KEY,
    cik          INTEGER NOT NULL,
    form         TEXT NOT NULL,
    filed        TEXT NOT NULL,
    report_date  TEXT,
    items        TEXT,
    primary_doc  TEXT
);
CREATE INDEX IF NOT EXISTS idx_sub_filings_cik ON sub_filings(cik, filed);

CREATE TABLE IF NOT EXISTS facts (
    cik      INTEGER NOT NULL,
    concept  TEXT NOT NULL,
    tag      TEXT NOT NULL,
    start    TEXT,
    end      TEXT NOT NULL,
    val      REAL NOT NULL,
    form     TEXT,
    fp       TEXT,
    filed    TEXT NOT NULL,
    accn     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_facts_cik ON facts(cik, concept);

CREATE TABLE IF NOT EXISTS text_flags (
    accession  TEXT NOT NULL,
    flag       TEXT NOT NULL,
    cik        INTEGER NOT NULL,
    form       TEXT,
    filed      TEXT NOT NULL,
    PRIMARY KEY (accession, flag, cik)
);
CREATE INDEX IF NOT EXISTS idx_text_flags_cik ON text_flags(cik, flag, filed);

CREATE TABLE IF NOT EXISTS search_windows (
    query    TEXT NOT NULL,
    start    TEXT NOT NULL,
    end      TEXT NOT NULL,
    hits     INTEGER NOT NULL,
    fetched  INTEGER NOT NULL,
    PRIMARY KEY (query, start)
);

-- ===== Screen and signals =====

-- Candidates of the day
CREATE TABLE IF NOT EXISTS track_screen (
    track      TEXT NOT NULL,
    cik        INTEGER NOT NULL,
    as_of      TEXT NOT NULL,
    event_date TEXT,
    ticker     TEXT,
    name       TEXT,
    passed     INTEGER NOT NULL,
    signal     INTEGER NOT NULL,
    score      INTEGER,
    ratio      REAL,
    price      REAL,
    market_cap REAL,
    data       TEXT NOT NULL,
    PRIMARY KEY (track, cik)
);

-- The core facts of a signal never change after creation (the hash proves it). Status columns are updated.
CREATE TABLE IF NOT EXISTS signals (
    id            INTEGER PRIMARY KEY,
    cik           INTEGER NOT NULL,
    ticker        TEXT NOT NULL,
    name          TEXT,
    track         TEXT NOT NULL,
    created_at    INTEGER NOT NULL,
    signal_date   TEXT NOT NULL,
    score         INTEGER NOT NULL,
    grade         TEXT,
    threshold     INTEGER,
    regime        TEXT,
    ref_price     REAL NOT NULL,
    entry_low     REAL,
    entry_high    REAL,
    stop_pct      REAL,
    stop          REAL,
    t1            REAL,
    t2            REAL,
    cost          REAL,
    hold_days     INTEGER,
    snapshot      TEXT NOT NULL,
    hash          TEXT NOT NULL,
    status        TEXT NOT NULL,
    status_date   TEXT,
    entry_date    TEXT,
    entry_price   REAL,
    exit_date     TEXT,
    exit_reason   TEXT,
    ret_net       REAL,
    max_gain      REAL,
    max_dd        REAL,
    last_price    REAL,
    last_date     TEXT,
    t1_hit        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_signals_cik ON signals(cik, signal_date);
CREATE INDEX IF NOT EXISTS idx_signals_status ON signals(status);

CREATE TABLE IF NOT EXISTS signal_events (
    id         INTEGER PRIMARY KEY,
    signal_id  INTEGER NOT NULL,
    date       TEXT NOT NULL,
    kind       TEXT NOT NULL,
    price      REAL,
    text       TEXT,
    created    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_signal_events ON signal_events(signal_id, date);

-- Compact summary of signals removed in resets (about 200 bytes per signal, no events
-- or reasoning), so tracking history is kept without using disk space.
CREATE TABLE IF NOT EXISTS signal_archive (
    id          INTEGER PRIMARY KEY,
    reset_date  TEXT NOT NULL,
    label       TEXT,
    signal_id   INTEGER,
    track       TEXT,
    tier        TEXT,
    cik         INTEGER,
    ticker      TEXT,
    signal_date TEXT,
    entry_date  TEXT,
    entry_price REAL,
    last_price  REAL,
    last_date   TEXT,
    exit_date   TEXT,
    status      TEXT,
    exit_reason TEXT,
    ret_net     REAL,
    max_gain    REAL,
    t1_hit      INTEGER,
    iwm_ret     REAL,
    days        INTEGER
);
CREATE INDEX IF NOT EXISTS idx_signal_archive ON signal_archive(reset_date);

CREATE TABLE IF NOT EXISTS company_profile (
    cik          INTEGER PRIMARY KEY,
    ticker       TEXT,
    description  TEXT,
    homepage     TEXT,
    employees    INTEGER,
    list_date    TEXT,
    sic_desc     TEXT,
    fetched      INTEGER NOT NULL,
    status       TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key      TEXT PRIMARY KEY,
    value    TEXT,
    updated  INTEGER
);

CREATE TABLE IF NOT EXISTS watchlist (
    cik    INTEGER PRIMARY KEY,
    added  INTEGER NOT NULL,
    note   TEXT
);

CREATE TABLE IF NOT EXISTS journal (
    signal_id  INTEGER PRIMARY KEY,
    took       INTEGER,
    price      REAL,
    note       TEXT,
    updated    INTEGER NOT NULL
);

-- Ownership filings: 13D/13G (owners above 5%) and Form 144 (planned insider sale). Source SEC EDGAR.
CREATE TABLE IF NOT EXISTS holder_filings (
    accession   TEXT PRIMARY KEY,
    cik         INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    form        TEXT NOT NULL,
    filed       TEXT NOT NULL,
    filer       TEXT,
    shares      REAL,
    pct         REAL,
    value       REAL,
    event_date  TEXT,
    relation    TEXT,
    purpose     TEXT,
    parsed      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_holder_filings_cik ON holder_filings(cik, filed);

-- Short interest (FINRA, twice a month)
CREATE TABLE IF NOT EXISTS short_interest (
    ticker       TEXT NOT NULL,
    settle_date  TEXT NOT NULL,
    short_qty    REAL,
    prev_qty     REAL,
    avg_volume   REAL,
    days_cover   REAL,
    PRIMARY KEY (ticker, settle_date)
);

-- Customer concentration: sentences in the 10-K that state a customer's share of sales
CREATE TABLE IF NOT EXISTS customer_notes (
    cik        INTEGER PRIMARY KEY,
    accession  TEXT,
    form       TEXT,
    filed      TEXT,
    max_pct    REAL,
    sentences  TEXT,
    fetched    TEXT NOT NULL
);

-- Warrants (collectors/warrants.py): count and price from XBRL data, terms and sentences from the report text
CREATE TABLE IF NOT EXISTS warrant_notes (
    cik        INTEGER PRIMARY KEY,
    accession  TEXT,
    form       TEXT,
    filed      TEXT,
    xbrl       TEXT,
    mentions   INTEGER,
    terms      TEXT,
    pairs      TEXT,
    sentences  TEXT,
    fetched    TEXT NOT NULL,
    conv       TEXT,
    atm        TEXT
);

-- Fear & greed index (mood.py): one row per trading day, recalculated every morning
CREATE TABLE IF NOT EXISTS mood_daily (
    date   TEXT PRIMARY KEY,
    value  REAL NOT NULL,
    level  TEXT,
    comps  TEXT
);

-- AI analysis of the annual report (ai.py): one row per company, renewed when a new report appears
CREATE TABLE IF NOT EXISTS ai_analysis (
    cik             INTEGER PRIMARY KEY,
    docs            TEXT,
    model           TEXT,
    prompt_version  TEXT,
    created         TEXT NOT NULL,
    result          TEXT,
    error           TEXT
);

CREATE TABLE IF NOT EXISTS company_metrics (
    cik              INTEGER PRIMARY KEY,
    computed_at      INTEGER NOT NULL,
    ticker           TEXT,
    name             TEXT,
    exchange         TEXT,
    active           INTEGER,
    last_close       REAL,
    last_close_date  TEXT,
    shares           REAL,
    shares_date      TEXT,
    shares_prev      REAL,
    dilution_pct     REAL,
    market_cap       REAL,
    cash             REAL,
    cash_date        TEXT,
    op_cf_ttm        REAL,
    runway_months    REAL,
    revenue_ttm      REAL,
    net_income_ttm   REAL,
    assets           REAL,
    liabilities      REAL,
    equity           REAL,
    flags            TEXT,
    red_flags        INTEGER NOT NULL DEFAULT 0,
    yellow_flags     INTEGER NOT NULL DEFAULT 0
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


@contextlib.contextmanager
def db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


MIGRATIONS = [
    # (table, column, alter statement)
    ("warrant_notes", "conv", "ALTER TABLE warrant_notes ADD COLUMN conv TEXT"),
    ("warrant_notes", "atm", "ALTER TABLE warrant_notes ADD COLUMN atm TEXT"),
    ("insider_trades", "issuer_ticker", "ALTER TABLE insider_trades ADD COLUMN issuer_ticker TEXT"),
    ("company_metrics", "fscore", "ALTER TABLE company_metrics ADD COLUMN fscore INTEGER"),
    ("company_metrics", "fscore_n", "ALTER TABLE company_metrics ADD COLUMN fscore_n INTEGER"),
    ("company_info", "website", "ALTER TABLE company_info ADD COLUMN website TEXT"),
    ("company_info", "phone", "ALTER TABLE company_info ADD COLUMN phone TEXT"),
    ("company_info", "address", "ALTER TABLE company_info ADD COLUMN address TEXT"),
    ("company_info", "former_names", "ALTER TABLE company_info ADD COLUMN former_names TEXT"),
    ("signals", "exit_rule", "ALTER TABLE signals ADD COLUMN exit_rule TEXT"),
    ("signals", "bench_med", "ALTER TABLE signals ADD COLUMN bench_med REAL"),
    ("company_profile", "shares", "ALTER TABLE company_profile ADD COLUMN shares REAL"),
    ("company_profile", "shares_date", "ALTER TABLE company_profile ADD COLUMN shares_date TEXT"),
    ("signals", "bench_n", "ALTER TABLE signals ADD COLUMN bench_n INTEGER"),
    ("signal_archive", "bench_med", "ALTER TABLE signal_archive ADD COLUMN bench_med REAL"),
    ("watchlist", "price_added", "ALTER TABLE watchlist ADD COLUMN price_added REAL"),
    ("watchlist", "date_added", "ALTER TABLE watchlist ADD COLUMN date_added TEXT"),
    ("watchlist", "tag", "ALTER TABLE watchlist ADD COLUMN tag TEXT"),
    ("company_metrics", "pb", "ALTER TABLE company_metrics ADD COLUMN pb REAL"),
    ("company_metrics", "fcf_ttm", "ALTER TABLE company_metrics ADD COLUMN fcf_ttm REAL"),
    ("company_metrics", "revenue_growth", "ALTER TABLE company_metrics ADD COLUMN revenue_growth REAL"),
    ("company_metrics", "ebit_ttm", "ALTER TABLE company_metrics ADD COLUMN ebit_ttm REAL"),
    ("company_metrics", "assets_current", "ALTER TABLE company_metrics ADD COLUMN assets_current REAL"),
    ("company_metrics", "liabilities_current", "ALTER TABLE company_metrics ADD COLUMN liabilities_current REAL"),
]


def init_db() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with db() as conn:
        conn.executescript(SCHEMA)
        for table, column, ddl in MIGRATIONS:
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                conn.execute(ddl)
                if (table, column) == ("insider_trades", "issuer_ticker"):
                    # Ticker for already stored trades from the current stock list
                    conn.execute(
                        "UPDATE insider_trades SET issuer_ticker = (SELECT s.ticker FROM securities s "
                        "WHERE s.cik = insider_trades.issuer_cik AND s.is_common = 1 "
                        "ORDER BY s.active DESC, length(s.ticker), s.ticker LIMIT 1) "
                        "WHERE issuer_ticker IS NULL"
                    )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_insider_ticker_date ON insider_trades(issuer_ticker, tx_date)")
        _remove_research_tracks(conn)
        # The paper portfolio was removed (it overlapped with the signal page and watchlist)
        for table in ("paper_trades", "paper_positions", "paper_account"):
            conn.execute(f"DROP TABLE IF EXISTS {table}")


def _remove_research_tracks(conn) -> None:
    """Early research tracks A, V and K and the 2-year backtest were removed. A compact summary of their signals
    stays in the archive and the old tables are dropped to free disk space. Runs on every
    install, but only does something when there is something to remove."""
    n = conn.execute("SELECT COUNT(*) FROM signals WHERE track IN ('A', 'V', 'K')").fetchone()[0]
    if n:
        conn.execute("BEGIN")
        conn.execute(
            "INSERT INTO signal_archive (reset_date, label, signal_id, track, tier, cik, ticker, signal_date, "
            "entry_date, entry_price, last_price, last_date, exit_date, status, exit_reason, ret_net, max_gain, t1_hit) "
            "SELECT '2026-11-22 00:00', 'Research tracks A, V, K removed 2026-11-22', id, track, track, cik, "
            "ticker, signal_date, entry_date, entry_price, last_price, last_date, exit_date, status, exit_reason, "
            "ret_net, max_gain, t1_hit FROM signals WHERE track IN ('A', 'V', 'K')")
        ids = "SELECT id FROM signals WHERE track IN ('A', 'V', 'K')"
        conn.execute(f"DELETE FROM signal_events WHERE signal_id IN ({ids})")
        conn.execute(f"DELETE FROM journal WHERE signal_id IN ({ids})")
        conn.execute("DELETE FROM signals WHERE track IN ('A', 'V', 'K')")
        conn.execute("COMMIT")
    conn.execute("DELETE FROM track_screen WHERE track IN ('V', 'K')")
    for table in ("backtest_trades", "backtest_runs", "screen_results"):
        conn.execute(f"DROP TABLE IF EXISTS {table}")
