from __future__ import annotations
import sqlite3
from datetime import datetime, timedelta, timezone
SCHEMA = "\nCREATE TABLE IF NOT EXISTS employers (\n    id              INTEGER PRIMARY KEY,\n    norm            TEXT NOT NULL UNIQUE,     -- normalized name, dedupe key\n    name            TEXT NOT NULL,            -- legal name as listed by E-Verify\n    dba             TEXT,                     -- doing-business-as names, ' | ' separated\n    size_label      TEXT,\n    size_rank       INTEGER DEFAULT 0,\n    everify_plus    INTEGER DEFAULT 0,\n    enrolled        TEXT,\n    hiring_sites    INTEGER,\n    states          TEXT,\n    source          TEXT DEFAULT 'everify',   -- everify | manual (data/companies.csv)\n    everify         INTEGER DEFAULT 1,        -- 1 if on the E-Verify list\n    careers_url     TEXT,                     -- set for manually added companies\n    -- discovery lifecycle:  pending -> found\n    --                       pending -> no_board -(retry with backoff)-> ... -> gave_up\n    status          TEXT DEFAULT 'pending',\n    attempts        INTEGER DEFAULT 0,        -- clean misses (network errors don't count)\n    next_check_at   TEXT,                     -- when a no_board employer is due for a retry\n    discovery_checked_at TEXT                 -- last time we probed ATSes for this employer\n);\n\nCREATE TABLE IF NOT EXISTS boards (\n    ats          TEXT NOT NULL,\n    slug         TEXT NOT NULL,\n    employer_id  INTEGER NOT NULL REFERENCES employers(id),\n    board_name   TEXT,\n    confidence   TEXT NOT NULL,               -- verified | slug | manual\n    active       INTEGER NOT NULL DEFAULT 1,\n    fail_count   INTEGER NOT NULL DEFAULT 0,\n    last_ok_at   TEXT,\n    last_error   TEXT,\n    empty_since  TEXT,                        -- board has had 0 jobs since; scraped less often\n    PRIMARY KEY (ats, slug)\n);\n\nCREATE TABLE IF NOT EXISTS jobs (\n    id          TEXT PRIMARY KEY,             -- ats:slug:job_id\n    ats         TEXT NOT NULL,\n    slug        TEXT NOT NULL,\n    employer_id INTEGER NOT NULL,\n    title       TEXT NOT NULL,\n    location    TEXT,\n    department  TEXT,\n    url         TEXT NOT NULL,\n    remote      INTEGER DEFAULT 0,\n    us          INTEGER,                      -- 1 / 0 / NULL(unknown)\n    states      TEXT,                         -- comma separated codes\n    level       TEXT,\n    posted_at   TEXT,\n    first_seen  TEXT NOT NULL,\n    last_seen   TEXT NOT NULL,\n    closed_at   TEXT,\n    orig_seen   TEXT,                         -- earliest date this posting (same title+place) was seen, across reposts\n    flags       TEXT DEFAULT '',              -- from the title (recomputed each run): evergreen, clearance\n    desc_checked TEXT,                        -- when the description was scanned (once per job)\n    desc_flags  TEXT DEFAULT '',              -- from the description: citizenship, no_sponsorship\n    flag_note   TEXT                          -- the sentence that triggered desc_flags (for spot checks)\n);\n\n-- Remembers postings by title+location so a delete-and-repost keeps its original date.\nCREATE TABLE IF NOT EXISTS job_fingerprints (\n    employer_id INTEGER NOT NULL,\n    fp          TEXT NOT NULL,\n    first_seen  TEXT NOT NULL,                -- YYYY-MM-DD\n    last_seen   TEXT NOT NULL,\n    PRIMARY KEY (employer_id, fp)\n);\nCREATE INDEX IF NOT EXISTS jobs_board ON jobs(ats, slug);\nCREATE INDEX IF NOT EXISTS jobs_open ON jobs(closed_at);\n\nCREATE INDEX IF NOT EXISTS employers_status ON employers(status, next_check_at);\n\nCREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);\n"
_MIGRATIONS = {'employers': {'source': "TEXT DEFAULT 'everify'", 'everify': 'INTEGER DEFAULT 1', 'careers_url': 'TEXT', 'status': "TEXT DEFAULT 'pending'", 'attempts': 'INTEGER DEFAULT 0', 'next_check_at': 'TEXT'}, 'boards': {'empty_since': 'TEXT'}, 'jobs': {'orig_seen': 'TEXT', 'flags': "TEXT DEFAULT ''", 'desc_checked': 'TEXT', 'desc_flags': "TEXT DEFAULT ''", 'flag_note': 'TEXT'}}

def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def ts(days: float=0) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).replace(microsecond=0).isoformat()

def _migrate(conn: sqlite3.Connection) -> None:
    for table, cols in _MIGRATIONS.items():
        have = {r[1] for r in conn.execute(f'PRAGMA table_info({table})')}
        for col, decl in cols.items():
            if col not in have:
                conn.execute(f'ALTER TABLE {table} ADD COLUMN {col} {decl}')
    conn.execute("UPDATE employers SET status='found'\n                    WHERE status='pending' AND id IN (SELECT employer_id FROM boards WHERE active=1)")

def connect(path: str='opt.db') -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    tables, _, rest = SCHEMA.partition('CREATE INDEX IF NOT EXISTS employers_status')
    conn.executescript(tables)
    _migrate(conn)
    conn.executescript('CREATE INDEX IF NOT EXISTS employers_status' + rest)
    conn.commit()
    return conn

def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute('INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, value))
