import json
import sqlite3
from contextlib import contextmanager

from .config import DB_PATH, DEFAULT_SETTINGS

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    institution TEXT NOT NULL,          -- hsbc, kotak, yes, ...
    type TEXT NOT NULL,                 -- savings | credit_card | wallet | loan | cash
    number_hint TEXT,                   -- last digits seen on statements
    credit_limit REAL,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    account_id INTEGER REFERENCES accounts(id),
    parser TEXT,
    status TEXT NOT NULL,               -- ok | failed | duplicate_file | needs_password | undone
    n_added INTEGER DEFAULT 0,
    n_duplicates INTEGER DEFAULT 0,
    period_start TEXT,
    period_end TEXT,
    closing_balance REAL,
    statement_due REAL,                 -- credit cards: total amount due
    error TEXT,
    imported_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_imports_sha ON imports(sha256);

-- What an import needs in order to be undone -----------------------------------
-- Every stored row a file contained, including ones skipped as duplicates: undoing one of two
-- overlapping statements must not remove rows the other one also has.
CREATE TABLE IF NOT EXISTS import_seen (
    import_id INTEGER NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
    txn_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    PRIMARY KEY (import_id, txn_id)
);
CREATE INDEX IF NOT EXISTS idx_seen_txn ON import_seen(txn_id);

CREATE TABLE IF NOT EXISTS import_undo (
    import_id INTEGER PRIMARY KEY REFERENCES imports(id) ON DELETE CASCADE,
    data TEXT NOT NULL                  -- JSON: account changes, or the investments it replaced
);

-- The entry you logged by hand, as it was before a statement row replaced it.
CREATE TABLE IF NOT EXISTS merged_manual (
    txn_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    data TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,          -- display name
    aliases TEXT NOT NULL DEFAULT '[]', -- JSON list of counterparty strings
    relation TEXT,                      -- friend | family | colleague | other
    track_balance INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    import_id INTEGER REFERENCES imports(id),
    date TEXT NOT NULL,                 -- ISO yyyy-mm-dd
    amount REAL NOT NULL,               -- signed: negative = money out of this account
    description TEXT NOT NULL,
    counterparty TEXT,                  -- normalized payee / payer
    channel TEXT,                       -- UPI | IMPS | NEFT | RTGS | CARD | ATM | NACH | CHQ | OTHER
    ref TEXT,
    balance REAL,
    fx_amount REAL,                     -- original foreign-currency amount, if any
    fx_currency TEXT,
    category TEXT,
    kind TEXT NOT NULL DEFAULT 'expense', -- expense | income | refund | transfer | cc_payment | investment | p2p
    cat_source TEXT NOT NULL DEFAULT 'none', -- user | user_rule | rule | llm | heuristic | none
    person_id INTEGER REFERENCES people(id),
    iou INTEGER NOT NULL DEFAULT 0,     -- 1 = money lent/borrowed, counts toward a person's balance, not spending
    transfer_id INTEGER,                -- matched counterpart transaction (self transfer / card payment)
    tax_tag TEXT,                       -- 80C | 80D | NULL
    notes TEXT,
    excluded INTEGER NOT NULL DEFAULT 0,
    hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_txn_date ON transactions(date);
CREATE INDEX IF NOT EXISTS idx_txn_cp ON transactions(counterparty);
CREATE INDEX IF NOT EXISTS idx_txn_acct ON transactions(account_id, date);

-- Split of a transaction you paid on someone's behalf: share is owed back to you.
CREATE TABLE IF NOT EXISTS splits (
    id INTEGER PRIMARY KEY,
    txn_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES people(id),
    share REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    name TEXT PRIMARY KEY,
    grp TEXT NOT NULL,                  -- Essentials | Lifestyle | Financial | Income | Transfers
    kind TEXT NOT NULL DEFAULT 'expense',
    tax_tag TEXT
);

-- Counterparty/description rules. Later user rules win over seed rules via priority.
CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY,
    pattern TEXT NOT NULL,
    match_type TEXT NOT NULL DEFAULT 'contains', -- contains | exact | regex
    field TEXT NOT NULL DEFAULT 'any',            -- counterparty | description | any
    category TEXT,
    kind TEXT,
    person_id INTEGER REFERENCES people(id),
    priority INTEGER NOT NULL DEFAULT 10,         -- seed 10, llm 20, user 100
    source TEXT NOT NULL DEFAULT 'seed',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(pattern, match_type, field)
);

CREATE TABLE IF NOT EXISTS budgets (
    category TEXT PRIMARY KEY,
    monthly_limit REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS recurring (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,           -- normalized counterparty
    name TEXT NOT NULL,
    category TEXT,
    cadence TEXT,                       -- weekly | monthly | quarterly | yearly
    avg_amount REAL,
    last_amount REAL,
    prev_amount REAL,
    last_date TEXT,
    next_date TEXT,
    occurrences INTEGER,
    status TEXT NOT NULL DEFAULT 'active', -- active | cancelled | ignored | lapsed
    user_confirmed INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT
);

-- Investments --------------------------------------------------------------
CREATE TABLE IF NOT EXISTS holdings (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,               -- cas_mf | cas_demat | broker | manual
    asset_type TEXT NOT NULL,           -- mf | stock | etf | bond | fd | ppf | epf | nps | gold | other
    name TEXT NOT NULL,
    isin TEXT,
    amfi TEXT,
    symbol TEXT,
    folio TEXT,
    units REAL,
    invested REAL,                      -- cost basis
    price REAL,
    value REAL,
    price_date TEXT,
    interest_rate REAL,                 -- manual fixed-income assets
    start_date TEXT,
    maturity_date TEXT,
    tax_tag TEXT,                       -- e.g. 80C for ELSS / PPF
    meta TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(source, asset_type, name, folio)
);

CREATE TABLE IF NOT EXISTS inv_transactions (
    id INTEGER PRIMARY KEY,
    holding_id INTEGER NOT NULL REFERENCES holdings(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    type TEXT NOT NULL,                 -- buy | sell | dividend | interest | contribution | tax | other
    amount REAL NOT NULL,               -- cash amount, positive
    units REAL,
    price REAL,
    description TEXT,
    hash TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS stock_trades (
    id INTEGER PRIMARY KEY,
    symbol TEXT NOT NULL,
    isin TEXT,
    date TEXT NOT NULL,
    side TEXT NOT NULL,                 -- buy | sell
    qty REAL NOT NULL,
    price REAL NOT NULL,
    hash TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS liabilities (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL,                 -- loan | other
    outstanding REAL NOT NULL,
    emi REAL,
    interest_rate REAL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    target_amount REAL NOT NULL,
    target_date TEXT,
    linked_holdings TEXT NOT NULL DEFAULT '[]', -- JSON list of holding ids counted toward the goal
    saved_manual REAL NOT NULL DEFAULT 0,
    monthly_contribution REAL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS networth_snapshots (
    date TEXT PRIMARY KEY,              -- month end
    cash REAL, investments REAL, liabilities REAL, net_worth REAL,
    breakdown TEXT
);

CREATE TABLE IF NOT EXISTS tax_entries (
    id INTEGER PRIMARY KEY,
    fy TEXT NOT NULL,                   -- e.g. 2026-27
    section TEXT NOT NULL,              -- 80C | 80D | 80CCD1B | other
    amount REAL NOT NULL,
    note TEXT
);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    type TEXT NOT NULL,                 -- budget | subscription_new | price_hike | large_txn | import | unusual
    severity TEXT NOT NULL DEFAULT 'info', -- info | warning | critical
    message TEXT NOT NULL,
    ref TEXT,
    dismissed INTEGER NOT NULL DEFAULT 0,
    UNIQUE(type, ref)
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def tx():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def rows(conn, sql, params=()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def one(conn, sql, params=()) -> dict | None:
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


def get_setting(conn, key):
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if r is None:
        return DEFAULT_SETTINGS.get(key)
    return json.loads(r["value"])


def set_setting(conn, key, value):
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)),
    )


def all_settings(conn) -> dict:
    out = dict(DEFAULT_SETTINGS)
    for r in conn.execute("SELECT key, value FROM settings"):
        out[r["key"]] = json.loads(r["value"])
    return out


DEFAULT_ACCOUNTS = [
    ("HSBC Savings", "hsbc", "savings"),
    ("Kotak Savings", "kotak", "savings"),
    ("Kotak Credit Card", "kotak", "credit_card"),
    ("Yes Bank Credit Card", "yes", "credit_card"),
    ("Cash", "cash", "cash"),  # for spends that never appear on a statement
]


SCHEMA_VERSION = 2


def _migrate(conn):
    """One-time fixes for databases created by older versions. New databases pass through unchanged."""
    v = conn.execute("PRAGMA user_version").fetchone()[0]
    if v < 1:
        # Taking cash out only moves money to the Cash account; what you buy with it is the spending.
        conn.execute("UPDATE categories SET grp='Transfers', kind='transfer' WHERE name='Cash Withdrawal'")
        conn.execute("UPDATE rules SET kind='transfer' WHERE category='Cash Withdrawal' AND kind='expense'")
        conn.execute("""UPDATE transactions SET kind='transfer'
                        WHERE category='Cash Withdrawal' AND kind IN ('expense','refund')""")
        # Payees categorized in Review used to miss their 80C / 80D tag.
        conn.execute("""UPDATE transactions SET tax_tag=(SELECT tax_tag FROM categories c WHERE c.name=category)
                        WHERE tax_tag IS NULL""")
    if v < 2:
        # Rows filled in by a rule you taught used to be locked as if chosen one by one. Unlock those that
        # still agree with their rule; anything that differs was a deliberate one-off choice.
        conn.execute("""UPDATE transactions SET cat_source='user_rule'
                        WHERE cat_source='user' AND channel != 'MANUAL'
                          AND iou = COALESCE((SELECT track_balance FROM people p WHERE p.id=person_id), 0)
                          AND EXISTS (SELECT 1 FROM rules r WHERE r.source='user' AND r.match_type='exact'
                                        AND r.field='counterparty' AND UPPER(r.pattern)=UPPER(counterparty)
                                        AND r.category=transactions.category)""")
    if v < SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _needs_upgrade() -> bool:
    if not DB_PATH.exists():
        return False
    conn = connect()
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION
    finally:
        conn.close()


def init_db():
    from . import backup
    from .seed import seed_categories_and_rules

    if _needs_upgrade():
        backup.create("before-upgrade")  # no-op for an empty database

    with tx() as conn:
        conn.executescript(SCHEMA)
        for name, inst, typ in DEFAULT_ACCOUNTS:
            conn.execute(
                "INSERT OR IGNORE INTO accounts(name, institution, type) VALUES (?,?,?)",
                (name, inst, typ),
            )
        seed_categories_and_rules(conn)
        _migrate(conn)
