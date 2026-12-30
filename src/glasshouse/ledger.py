"""The evidence ledger: a SQLite database where every record traces to a
public primary source.

Invariants (enforced by `integrity_check`, run in CI):
  - every enforcement action has source_url + retrieval_date
  - every resolution_type is from RESOLUTION_TYPES; `unverified` rows and
    rows without a primary_ref are quarantined (reported, not publishable)
  - every vote row references a filing row
  - every fuzzy entity match is logged in match_log
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .http import DATA_DIR, SourceError

DB_PATH = DATA_DIR / "glasshouse.db"

# N-PX reports meeting dates as US 'MM/DD/YYYY'. Stored verbatim — that is
# what the source said, and provenance outranks convenience — but NEVER sorted
# or compared as stored: '12/31/2024' > '06/30/2025' lexicographically. On the
# live ledger MAX(meeting_date) returned 12/31/2024 while the latest meeting
# was 2025-06-30, so published coverage bounds were wrong and every
# "most recent evidence" LIMIT picked the wrong rows. Sort on this instead.
# The GLOB guard passes any value already in ISO through untouched.
# The release/analysis boundary for votes. Excluded: single-parser `legacy_html` rows
# (LEGACY_PARSED; a different management_recommendation meaning) and any legacy_format NOT in
# PROMOTED_LEGACY_FORMATS (an unknown future format stays out until promoted here). Included:
# XML votes (legacy_format NULL) and the 2022-23 text-filing rows each read by two agreeing
# parsers. The name is historical; the predicate is "nothing unpromoted leaks". ONE predicate,
# used everywhere votes ship or are analysed; unqualified so it works with or without a `v.`
# alias (filings has neither column).
PROMOTED_LEGACY_FORMATS = ("proxyedge", "iss_text", "iss_html", "issueno", "issueno_html", "regvoted", "regvoted_html",
                           "fedflat", "dodgecox")
_PROMOTED_SQL = ",".join(f"'{f}'" for f in PROMOTED_LEGACY_FORMATS)
NON_LEGACY_VOTE_SQL = (f"IFNULL(vote_source,'') != 'legacy_html' AND "
                       f"(legacy_format IS NULL OR legacy_format IN ({_PROMOTED_SQL}))")


def non_legacy_vote_sql(alias: str = "") -> str:
    """NON_LEGACY_VOTE_SQL (XML + promoted two-parser legacy rows) qualified with an alias."""
    p = f"{alias}." if alias else ""
    return (f"IFNULL({p}vote_source,'') != 'legacy_html' AND "
            f"({p}legacy_format IS NULL OR {p}legacy_format IN ({_PROMOTED_SQL}))")


def iso_meeting_date(col: str = "meeting_date") -> str:
    # Filers write 06/30/2025 or, since 2026, 9/30/2025 — both are M/D/YYYY;
    # one filing writes M/D/YY; one writes YYYYMMDD. Precision over recall: a
    # value becomes ISO only through those month-first readings AND only if the
    # result is a real calendar date (SQLite date() round-trips it). Anything
    # else is returned unchanged and counts as unreadable: e.g. 30/07/2023,
    # 00/24/2024 (0001135428-24-000121 prints a minute in the first field, so
    # no day-first reading is ever taken), 02/30/2024, '00', '148850'.
    rest = f"substr({col}, instr({col},'/')+1)"
    a = f"CAST(substr({col},1,instr({col},'/')-1) AS INTEGER)"
    b = f"CAST(substr({rest},1,instr({rest},'/')-1) AS INTEGER)"
    cand = (f"CASE WHEN {col} GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]' "
            f"THEN substr({col},1,4)||'-'||substr({col},5,2)||'-'||substr({col},7,2) "
            f"WHEN {col} GLOB '[0-9]*/[0-9]*/[0-9][0-9][0-9][0-9]' "
            f"AND length({col}) <= 10 "
            f"THEN substr({rest}, instr({rest},'/')+1)||'-'||"
            f"printf('%02d', {a})||'-'||printf('%02d', {b}) "
            # one 2024 Wellington N-PX writes M/D/YY (01/23/24): N-PX began in 2003
            f"WHEN {col} GLOB '[0-9]*/[0-9]*/[0-9][0-9]' AND length({col}) <= 8 "
            f"THEN '20'||substr({rest}, instr({rest},'/')+1)||'-'||"
            f"printf('%02d', {a})||'-'||printf('%02d', {b}) "
            f"ELSE {col} END")
    # The candidate is built ONCE per row (bound in an inner query): pasting it three
    # times made a release datasheet run for hours (2026-11-23).
    return (f"(SELECT CASE WHEN date(_c) = _c THEN _c ELSE _r END "
            f"FROM (SELECT {cand} AS _c, {col} AS _r))")


ISO_MEETING_DATE = iso_meeting_date()

# Legally distinct outcomes — never collapsed. See METHODOLOGY.md.
RESOLUTION_TYPES = frozenset({
    "guilty_plea",
    "dpa",
    "npa",
    "civil_settlement",
    "civil_violation",
    "administrative_action",
    "board_order",
    "debarment",
    "sanction_designation",
    "expulsion",
    "allegation",      # pending dockets — NEVER reported as findings
    "unverified",      # quarantined until a human checks the primary source
})

SCHEMA = """
CREATE TABLE IF NOT EXISTS institutions (
    id            TEXT PRIMARY KEY,
    display_name  TEXT NOT NULL,
    cik           TEXT,
    type          TEXT,
    country       TEXT
);

CREATE TABLE IF NOT EXISTS filings (
    accession        TEXT PRIMARY KEY,
    cik              TEXT NOT NULL,
    institution_id   TEXT REFERENCES institutions(id),
    form_type        TEXT NOT NULL,
    filing_date      TEXT,
    period_of_report TEXT,
    report_type      TEXT,             -- N-PX cover reportType (notice vs voting report)
    source_url       TEXT NOT NULL,
    retrieval_date   TEXT NOT NULL,
    notes            TEXT,
    partial          INTEGER NOT NULL DEFAULT 0  -- 1: a limited run (--max-tables) stopped
                                                 -- before the last table; ingest redoes it
);

CREATE TABLE IF NOT EXISTS fund_series (
    series_id TEXT NOT NULL,
    accession TEXT NOT NULL REFERENCES filings(accession),
    name      TEXT,
    lei       TEXT,
    PRIMARY KEY (series_id, accession)
);

CREATE TABLE IF NOT EXISTS votes (
    id                        INTEGER PRIMARY KEY,
    accession                 TEXT NOT NULL REFERENCES filings(accession),
    issuer_name               TEXT,
    cusip                     TEXT,
    isin                      TEXT,
    meeting_date              TEXT,
    vote_description          TEXT,
    category_type             TEXT,
    vote_source               TEXT,
    shares_on_loan            REAL,
    vote_series               TEXT,
    how_voted                 TEXT,
    shares_voted              REAL,
    management_recommendation TEXT
);
CREATE INDEX IF NOT EXISTS idx_votes_cusip  ON votes(cusip);
CREATE INDEX IF NOT EXISTS idx_votes_issuer ON votes(issuer_name);

-- Operator-only: per-document parse/agreement stats of legacy ProxyEdge N-PX filings.
CREATE TABLE IF NOT EXISTS legacy_parse (
    accession         TEXT NOT NULL,
    document          TEXT NOT NULL,
    meetings          INTEGER,
    rows_a            INTEGER,
    rows_b            INTEGER,
    agreed            INTEGER,
    a_only            INTEGER,
    b_only            INTEGER,
    disagreement_rate REAL,
    funds_unmapped    TEXT,
    rows_inserted     INTEGER,
    parsed_at         TEXT,
    rows_dropped_disputed     INTEGER,
    meetings_dropped_disputed INTEGER,
    order_resets              INTEGER,
    order_repeats             INTEGER,
    rows_dropped_order        INTEGER,
    parser_version            TEXT,
    series_fallback           TEXT   -- headings mapped via the SEC series dataset: [(heading, series, rows)]
);

CREATE TABLE IF NOT EXISTS enforcement_actions (
    id              INTEGER PRIMARY KEY,
    agency          TEXT NOT NULL,
    company_name    TEXT NOT NULL,
    action_date     TEXT,
    resolution_type TEXT NOT NULL,
    penalty_usd     INTEGER,
    primary_ref     TEXT,
    description     TEXT,
    source_url      TEXT NOT NULL,
    retrieval_date  TEXT NOT NULL,
    source_kind     TEXT NOT NULL DEFAULT 'live',   -- live | curated_snapshot
    is_allegation   INTEGER NOT NULL DEFAULT 0,
    UNIQUE (agency, company_name, action_date, primary_ref)
);
CREATE INDEX IF NOT EXISTS idx_enf_company ON enforcement_actions(company_name);

CREATE TABLE IF NOT EXISTS entities (
    id              INTEGER PRIMARY KEY,
    canonical_name  TEXT UNIQUE NOT NULL,
    normalized_name TEXT NOT NULL,
    cik             TEXT,
    lei             TEXT,
    country         TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_entities_norm ON entities(normalized_name);

CREATE TABLE IF NOT EXISTS entity_cusips (
    cusip     TEXT PRIMARY KEY,
    entity_id INTEGER NOT NULL REFERENCES entities(id)
);

CREATE TABLE IF NOT EXISTS holdings (
    id            INTEGER PRIMARY KEY,
    accession     TEXT NOT NULL REFERENCES filings(accession),
    issuer_name   TEXT,
    cusip         TEXT,
    title_class   TEXT,
    value_usd     INTEGER,           -- full dollars (SEC 13-F amendment, 2024)
    shares        REAL,
    shares_type   TEXT,              -- SH | PRN
    put_call      TEXT,
    discretion    TEXT,
    voting_sole   INTEGER,
    voting_shared INTEGER,
    voting_none   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_holdings_cusip ON holdings(cusip);

CREATE TABLE IF NOT EXISTS commitments (
    id                INTEGER PRIMARY KEY,
    institution_id    TEXT NOT NULL REFERENCES institutions(id),
    doc_label         TEXT NOT NULL,
    url               TEXT NOT NULL,
    retrieval_date    TEXT NOT NULL,
    sha256            TEXT NOT NULL,
    content_path      TEXT NOT NULL,
    content_type      TEXT,
    size_bytes        INTEGER,
    wayback_timestamp TEXT NOT NULL DEFAULT '',  -- '' = live fetch
    -- Version identity is the POLICY TEXT, not the bytes: CDN beacons
    -- (Akamai mPulse) carry a per-request token, so raw sha256 changes
    -- on every fetch of an unchanged policy. '' = text unreadable.
    text_sha256       TEXT NOT NULL DEFAULT '',
    -- THE version identity: SHA-256 of the identity text (the label's `body` span
    -- if configured, whitespace-normalised, no whitespace before a trademark
    -- sign). Derived from the stored file at ingest / by backfill; '' = the
    -- text is unreadable. Ships in the release so a restored ledger (no files)
    -- reproduces the same version count.
    identity_sha256   TEXT NOT NULL DEFAULT '',
    -- The identity_text normaliser version identity_sha256 was computed under
    -- (contradictions.IDENTITY_VERSION); a stale row is recomputed from its file.
    identity_version  INTEGER NOT NULL DEFAULT 0,
    -- 0, or the id of the earlier capture this one is a DECLARED REPRINT of (config
    -- `reprints`): its identity_sha256 is that capture's, so it is not a new version.
    reprint_of        INTEGER NOT NULL DEFAULT 0,
    -- What the DOCUMENT says about its own authorship, written by the
    -- manager's own software. Independent of both our hash and the Wayback
    -- timestamp. Corroboration only: a creation date is not a publication
    -- date, and nothing may present it as one.
    doc_created_at    TEXT NOT NULL DEFAULT '',
    doc_modified_at   TEXT NOT NULL DEFAULT '',
    doc_producer      TEXT NOT NULL DEFAULT '',
    -- SAI-printed versions only: the EDGAR filing date of the earliest filing
    -- that carried this text. The text was public by this date; it says nothing
    -- about when the manager first wrote it. '' = dated by wayback/retrieval.
    public_by         TEXT NOT NULL DEFAULT '',
    -- '' = fetched from the manager's own URL; 'edgar-sai' = a section extracted
    -- from a fund SAI on EDGAR (url is then that SAI document).
    via               TEXT NOT NULL DEFAULT '',
    -- 1 = replaced by a rebuild with different extraction settings. Rows are
    -- NEVER deleted (an id, once published, must never point at other text);
    -- readers and the release skip superseded rows.
    superseded        INTEGER NOT NULL DEFAULT 0,
    UNIQUE (institution_id, doc_label, sha256, wayback_timestamp, retrieval_date, public_by)
);

-- Every live capture ATTEMPT, including the ones that found nothing new and
-- the ones that failed. `commitments` only gains a row when the policy text
-- changes, so on its own it cannot tell "confirmed unchanged this morning"
-- from "not looked at since June". Operator-internal: never published.
CREATE TABLE IF NOT EXISTS capture_attempts (
    id             INTEGER PRIMARY KEY,
    institution_id TEXT NOT NULL,
    doc_label      TEXT NOT NULL,
    url            TEXT NOT NULL,
    attempted_at   TEXT NOT NULL,   -- ISO-8601, local time with offset
    outcome        TEXT NOT NULL CHECK (outcome IN ('new_version','unchanged','failed','needs_review',
                                           'accepted_outlier')),
    detail         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_capture_attempts_doc
    ON capture_attempts (institution_id, doc_label, id);

-- Every enforcement-source ingest RUN, including the ones that found nothing
-- new. `enforcement_actions` only gains a row when a record is new, so on its
-- own it cannot tell "checked this morning, nothing new" from "not looked at
-- since June". ok = 1 only when the fetch returned records (a blocked endpoint
-- that returns 0 is not a success). Operator-internal: never published.
CREATE TABLE IF NOT EXISTS ingest_runs (
    id       INTEGER PRIMARY KEY,
    source   TEXT NOT NULL,         -- CLI source name, e.g. doj_fcpa
    run_at   TEXT NOT NULL,         -- ISO-8601, local time with offset
    fetched  INTEGER NOT NULL,
    inserted INTEGER NOT NULL,
    ok       INTEGER NOT NULL CHECK (ok IN (0,1)),
    error    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ingest_runs_source ON ingest_runs (source, ok, id);

-- Coverage watermark of the last vote dedupe: every vote with id <= max_vote_id
-- had its is_duplicate flag computed by that run. Votes above it were ingested
-- since and may be unflagged duplicates. Operator-internal: never published.
CREATE TABLE IF NOT EXISTS dedupe_runs (
    id          INTEGER PRIMARY KEY,
    run_at      TEXT NOT NULL,
    max_vote_id INTEGER NOT NULL,
    marked      INTEGER NOT NULL,
    rules       TEXT               -- dedupe_rules() of that run
);

"""


# The date a commitment version was demonstrably public: the Wayback capture, else
# the EDGAR filing date of an SAI-printed version, else our own retrieval date.
VERSION_DATE_SQL = "COALESCE(NULLIF(wayback_timestamp,''), NULLIF(public_by,''), retrieval_date)"


def connect(db_path: Path | str = DB_PATH) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    # 60s busy timeout + WAL so reports can run while an ingest is writing.
    conn = sqlite3.connect(db_path, timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Migrations for ledgers created before a column or a rule existed."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(entities)")}
    if "country" not in cols:
        conn.execute("ALTER TABLE entities ADD COLUMN country TEXT DEFAULT ''")
        conn.commit()
    fcols = {r[1] for r in conn.execute("PRAGMA table_info(filings)")}
    if "partial" not in fcols:
        conn.execute("ALTER TABLE filings ADD COLUMN partial INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    if "rules" not in {r[1] for r in conn.execute("PRAGMA table_info(dedupe_runs)")}:
        conn.execute("ALTER TABLE dedupe_runs ADD COLUMN rules TEXT")
        conn.commit()
    vcols = {r[1] for r in conn.execute("PRAGMA table_info(votes)")}
    if "is_duplicate" not in vcols:
        conn.execute("ALTER TABLE votes ADD COLUMN is_duplicate INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    # Legacy (2022-23) ProxyEdge text votes: NULL for XML votes, 'proxyedge' for these.
    # for_against_management is the document's own For/Against-Management column, raw.
    # proposal_number: the printed item number of a legacy line (NULL for XML), so distinct items
    # with identical text stay apart in dedupe and the engine.
    for col in ("legacy_format", "for_against_management", "proposal_number"):
        if col not in vcols:
            conn.execute(f"ALTER TABLE votes ADD COLUMN {col} TEXT")
            conn.commit()
    # Guard stats + the parser version that produced a legacy filing's rows.
    lcols = {r[1] for r in conn.execute("PRAGMA table_info(legacy_parse)")}
    for col, typ in (("rows_dropped_disputed", "INTEGER"), ("meetings_dropped_disputed", "INTEGER"),
                     ("order_resets", "INTEGER"), ("order_repeats", "INTEGER"),
                     ("rows_dropped_order", "INTEGER"), ("parser_version", "TEXT"),
                     ("series_fallback", "TEXT")):
        if col not in lcols:
            conn.execute(f"ALTER TABLE legacy_parse ADD COLUMN {col} {typ}")
            conn.commit()
    ecols = {r[1] for r in conn.execute("PRAGMA table_info(enforcement_actions)")}
    if "is_duplicate" not in ecols:
        conn.execute("ALTER TABLE enforcement_actions ADD COLUMN is_duplicate "
                     "INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    ccols = {r[1] for r in conn.execute("PRAGMA table_info(commitments)")}
    if "text_sha256" not in ccols:
        conn.execute("ALTER TABLE commitments ADD COLUMN text_sha256 "
                     "TEXT NOT NULL DEFAULT ''")
        conn.commit()
    for col in ("doc_created_at", "doc_modified_at", "doc_producer", "public_by", "via",
                "identity_sha256"):
        if col not in ccols:
            conn.execute(f"ALTER TABLE commitments ADD COLUMN {col} "
                         "TEXT NOT NULL DEFAULT ''")
            conn.commit()
    for col in ("identity_version", "reprint_of"):
        if col not in ccols:
            conn.execute(f"ALTER TABLE commitments ADD COLUMN {col} "
                         "INTEGER NOT NULL DEFAULT 0")
            conn.commit()
    sql = (conn.execute("SELECT sql FROM sqlite_master WHERE name='capture_attempts'")
           .fetchone() or [""])[0] or ""
    if sql and "accepted_outlier" not in sql:
        # SQLite cannot alter a CHECK: rebuild this operator-internal log table.
        conn.executescript("""
            ALTER TABLE capture_attempts RENAME TO capture_attempts_old;
            CREATE TABLE capture_attempts (
                id INTEGER PRIMARY KEY, institution_id TEXT NOT NULL, doc_label TEXT NOT NULL,
                url TEXT NOT NULL, attempted_at TEXT NOT NULL,
                outcome TEXT NOT NULL CHECK (outcome IN
                    ('new_version','unchanged','failed','needs_review','accepted_outlier')),
                detail TEXT NOT NULL DEFAULT '');
            INSERT INTO capture_attempts SELECT id, institution_id, doc_label, url,
                attempted_at, outcome, detail FROM capture_attempts_old;
            DROP TABLE capture_attempts_old;
            DROP INDEX IF EXISTS idx_capture_attempts_doc;
            CREATE INDEX idx_capture_attempts_doc
                ON capture_attempts (institution_id, doc_label, id);""")
    if "superseded" not in {r[1] for r in conn.execute("PRAGMA table_info(commitments)")}:
        conn.execute("ALTER TABLE commitments ADD COLUMN superseded INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    old = conn.execute("SELECT sql FROM sqlite_master WHERE name='commitments'").fetchone()[0]
    if "wayback_timestamp, retrieval_date, public_by)" not in old:
        # A page may return to earlier bytes on a later day. SQLite cannot alter a UNIQUE:
        # rebuild this small table, every row and id unchanged, in one transaction.
        new = re.search(r"CREATE TABLE IF NOT EXISTS commitments \(.*?\n\);", SCHEMA, re.S).group()
        cols = ", ".join(r[1] for r in conn.execute("PRAGMA table_info(commitments)"))
        conn.executescript(
            "PRAGMA foreign_keys = OFF; BEGIN;"
            + new.replace("IF NOT EXISTS commitments", "commitments_new")
            + f"INSERT INTO commitments_new ({cols}) SELECT {cols} FROM commitments;"
            "DROP TABLE commitments; ALTER TABLE commitments_new RENAME TO commitments;"
            "COMMIT; PRAGMA foreign_keys = ON;")
        conn.commit()
    # Every analytic join goes votes→filings on accession; 2.8M rows pay for
    # this index many times per site build (found in review).
    conn.execute("CREATE INDEX IF NOT EXISTS idx_votes_accession ON votes(accession)")
    conn.commit()


# Filings whose votes are kept but never counted, because what they say about them is wrong.
# `engine.build` names new ones in its `shifted_filings`; add one only after reading it.
UNUSABLE_FILINGS = {
    "0001623632-24-001418": "Federated Hermes, 2024: gives the record date as the meeting date "
                            "(Home Depot 2024-03-18; its sister filings and all others 2024-05-16)",
    "0001353176-25-000010": "American Century Growth Funds, 2025: the table attached is that of another "
                            "trust, American Century Capital Portfolios (0000908186-25-000091)",
    "0000070858-24-000215": "Bank of America, 2024: restated the next day (0000070858-24-000218); two votes "
                            "it called not applicable were cast FOR",
    "0001193125-23-221517": "State Street, 2023: restated (0001193125-23-286261); what the restatement "
                            "does not repeat, the filer took back",
}
# The same for one fund of a filing: (accession, fund series).
UNUSABLE_FUNDS = {
    ("0001021408-24-005858", "S000027862"): "Invesco Quality Income Fund, a bond fund: the restatement "
                                            "0001193125-26-413255 gives these votes to S000064650",
    ("0001021408-24-007174", "S000028760"): "Columbia: the fund's own trust files the same votes in "
                                            "0001021408-24-007186",
    ("0001102598-24-000150", "S000003994"): "Pioneer High Yield Fund: its own trust files the same votes "
                                            "in 0001102598-24-000151",
}

# Filings whose votes are right and whose word on who proposed an item is wrong: the title says it
# instead (`proposer_sql`). `engine.build` names new ones in its `mislabelled_filings`.
UNUSABLE_LABELS = {
    "0001193125-26-375638": "JPMorgan, second amendment of 2026: calls auditors, pay and management's "
                            "nominees shareholder proposals, and real ones management's",
    "0001438934-24-001477": "Diamond Hill, 2023-24: calls every item the issuer's",
}


def vote_code(filed: str | None) -> str:
    """The vote as the rules read it. Vanguard files WITHHOLD also as "Withheld", MFS as "WITHOLD"."""
    code = (filed or "").strip().upper()
    return "WITHHOLD" if code in ("WITHHELD", "WITHOLD") else code


def proposer_sql(alias: str = "v") -> str:
    """Who put a vote line's item on the ballot: SECURITY HOLDER, ISSUER or UNKNOWN. As filed; where
    the filer left it blank (Global X 2023-25, Artisan 2024-25: 1,000 US proposals were missing) or
    its word is unusable, a title that begins with "shareholder proposal" says so itself. Nothing
    is guessed for the other lines: they are UNKNOWN."""
    title = f"LTRIM(LOWER({alias}.vote_description))"
    says = " OR ".join(f"{title} LIKE '{lead}{who}holder proposal%'"
                       for lead in ("", "a ", "the ", "to vote on a ") for who in ("share", "stock"))
    known = ",".join(f"'{acc}'" for acc in sorted(UNUSABLE_LABELS))
    return (f"(CASE WHEN IFNULL({alias}.vote_source,'') <> '' AND {alias}.accession NOT IN ({known}) "
            f"THEN {alias}.vote_source WHEN {says} THEN 'SECURITY HOLDER' ELSE 'UNKNOWN' END)")


def dedupe_rules() -> str:
    """Fingerprint of the rules that set `is_duplicate`. Flags set by other rules are stale."""
    import hashlib
    import inspect
    parts = [inspect.getsource(dedupe_votes), inspect.getsource(_superseded_ids), _PERIOD_ISO,
             NON_LEGACY_VOTE_SQL, repr(RESTATED_SHARE), repr(sorted(UNUSABLE_FILINGS)), repr(sorted(UNUSABLE_FUNDS))]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]


def dedupe_votes(conn: sqlite3.Connection, ciks: list[str] | None = None) -> int:
    """Flag every vote line that must not be counted: first the lines a later N-PX/A replaces
    (`_superseded_ids`), then exact repeats among what is left (same filer, period, security,
    meeting, proposal, series, direction AND share count: filers repeat a voteRecord once per
    share class, or file one exhibit twice). In that order the result does not depend on
    which filing was read first. Lines are flagged, never deleted.

    Known limit: two ballot items with the same printed text and the same shares cannot be
    told from a repeat, so they count once. This matters where a filer prints every nominee
    as "Election of Directors": such a slate counts as few lines, and a slate voted partly
    against is SPLIT, never a count of the nominees opposed.

    `ciks` scopes the run to those filers; exact, because no comparison spans two filers. A
    scoped run advances the coverage watermark only when every vote newer than the previous
    watermark belongs to the scoped filers. Only flags that change are written."""
    if ciks is not None:
        ciks = sorted({str(c) for c in ciks})
        if not ciks:
            return 0
    marks = ",".join("?" * len(ciks or ()))
    scope, args = (f"WHERE cik IN ({marks})", ciks) if ciks is not None else ("", [])
    prev = conn.execute("SELECT COALESCE(MAX(max_vote_id), 0) FROM dedupe_runs").fetchone()[0]
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS repeated (id INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM repeated")
    for acc in UNUSABLE_FILINGS:
        conn.execute("INSERT INTO repeated SELECT id FROM votes WHERE accession = ? "
                     f"AND {NON_LEGACY_VOTE_SQL}", (acc,))
    for acc, fund in UNUSABLE_FUNDS:
        conn.execute("INSERT OR IGNORE INTO repeated SELECT id FROM votes WHERE accession = ? "
                     f"AND vote_series = ? AND {NON_LEGACY_VOTE_SQL}", (acc, fund))
    periods: dict[tuple, list[tuple]] = defaultdict(list)       # same day: the original comes first
    for cik, period, acc, form in conn.execute(
            f"SELECT cik, {_PERIOD_ISO}, accession, form_type FROM filings {scope} "
            "ORDER BY filing_date, form_type, accession", args):
        periods[cik, period].append((acc, form))
    for filings in periods.values():
        conn.executemany("INSERT OR IGNORE INTO repeated VALUES (?)", _superseded_ids(conn, filings))
        # Read by accession: joined to `filings`, SQLite read all 100 million votes per period.
        conn.execute(
            f"""INSERT INTO repeated SELECT id FROM (
                 SELECT v.id, ROW_NUMBER() OVER (
                   PARTITION BY v.issuer_name, v.cusip, v.meeting_date, v.vote_description,
                                v.vote_series, v.how_voted, v.shares_voted,
                                COALESCE(v.proposal_number, '') ORDER BY v.id) AS nth
                 FROM votes v WHERE v.accession IN ({",".join("?" * len(filings))})
                   AND v.id NOT IN (SELECT id FROM repeated)) WHERE nth > 1""",
            [acc for acc, _form in filings])
    marked = conn.execute("SELECT COUNT(*) FROM repeated").fetchone()[0]
    conn.execute("UPDATE votes SET is_duplicate = 1 WHERE is_duplicate = 0 "
                 "AND id IN (SELECT id FROM repeated)")
    conn.execute(f"UPDATE votes SET is_duplicate = 0 WHERE is_duplicate != 0 "
                 f"AND accession IN (SELECT accession FROM filings {scope}) "
                 f"AND id NOT IN (SELECT id FROM repeated)", args)
    from datetime import datetime
    top = conn.execute("SELECT COALESCE(MAX(id), 0) FROM votes").fetchone()[0]
    covers_all = ciks is None or conn.execute(
        f"SELECT COUNT(*) FROM votes v JOIN filings f ON f.accession = v.accession "
        f"WHERE v.id > ? AND f.cik NOT IN ({marks})", [prev, *ciks]).fetchone()[0] == 0
    if covers_all:
        # A run over some filers leaves the others' flags to the rules of the run before.
        before = conn.execute("SELECT rules FROM dedupe_runs ORDER BY id DESC LIMIT 1").fetchone()
        conn.execute("INSERT INTO dedupe_runs (run_at, max_vote_id, marked, rules) VALUES (?,?,?,?)",
                     (datetime.now().astimezone().isoformat(timespec="seconds"), top, marked,
                      dedupe_rules() if ciks is None or before is None else before[0]))
    conn.commit()
    return marked


# Filers and EDGAR headers write one period as 06/30/2026 and as 2026-06-30.
_PERIOD_ISO = iso_meeting_date("period_of_report")
RESTATED_SHARE = 0.5    # an N-PX/A repeating more than this share of a filing's items restates it


def _superseded_ids(conn: sqlite3.Connection, filings: list[tuple[str, str]]) -> list[tuple[int]]:
    """Lines of one filer and period that a later N-PX/A replaces. `filings`: (accession, form),
    oldest first.

    An amendment always replaces the same ballot item (issuer, cusip, meeting, proposal,
    series). If it repeats more than RESTATED_SHARE of one fund's items of an earlier filing it
    restates that fund, and then replaces each of its meetings it gives at least as many lines for,
    even where it corrected the CUSIP, the company name or the wording (Invesco 2024: one
    Exxon vote shipped under two CUSIPs). An amendment that only adds items leaves the others alone, and a line of a
    meeting the restatement does not contain stays. Two original N-PX of one period never
    replace each other."""
    filings = [f for f in filings if f[1] in ("N-PX", "N-PX/A")]
    if not any(f[1] == "N-PX/A" for f in filings):
        return []
    lines = {acc: conn.execute(
        "SELECT id, issuer_name, cusip, meeting_date, vote_description, vote_series, "
        "COALESCE(proposal_number, ''), isin FROM votes WHERE accession = ?",
        (acc,)).fetchall() for acc, _form in filings}
    # 000000000 and the like name no security
    lines = {acc: [(*r[:2], "" if not set(r[2] or "") - set("0 -") else r[2], *r[3:]) for r in rows]
             for acc, rows in lines.items()}

    def meetings(r) -> list[tuple]:
        names = (r[2], r[7], re.sub(r"[^a-z0-9]", "", (r[1] or "").lower()))
        return [(r[5], r[3], kind, n) for kind, n in enumerate(names) if n]

    def by_name(r) -> tuple:
        return (re.sub(r"[^a-z0-9]", "", (r[1] or "").lower()), *r[3:7])

    out: set[int] = set()
    for later, (acc, form) in enumerate(filings):
        if form != "N-PX/A":
            continue
        items = {tuple(r[1:7]) for r in lines[acc]}
        named = {by_name(r) for r in lines[acc]}
        meets = Counter(m for r in lines[acc] for m in meetings(r))
        for earlier, _form in filings[:later]:
            total, same = Counter(), Counter()              # per fund: an amendment may
            for r in {tuple(r[1:7]): r for r in lines[earlier]}.values():     # restate one of many
                total[r[5]] += 1
                same[r[5]] += tuple(r[1:7]) in items or by_name(r) in named
            restates = {fund for fund, n in total.items() if same[fund] > RESTATED_SHARE * n}
            had = Counter(m for r in lines[earlier] for m in meetings(r))
            out |= {r[0] for r in lines[earlier] if tuple(r[1:7]) in items
                    or (r[5] in restates and any(meets[m] >= had[m] for m in meetings(r)))}
    return [(i,) for i in sorted(out)]


def _thousands_filings(conn: sqlite3.Connection) -> dict[str, tuple[float, int]]:
    """13-F filings whose values are in thousands, not dollars: {accession: (ratio, n)}.
    The implied price (value / shares) of n >= 20 securities is compared with the median of
    at least three other filers of the same quarter that agree with each other; an error of
    units shows as a ratio of 1/1000. With fewer witnesses nobody can say who is wrong."""
    from collections import defaultdict
    from statistics import median
    prices: dict = defaultdict(dict)
    for cik, acc, period, cusip, value, shares in conn.execute(
            "SELECT f.cik, h.accession, f.period_of_report, h.cusip, SUM(h.value_usd), SUM(h.shares) "
            "FROM holdings h JOIN filings f ON f.accession = h.accession "
            "WHERE f.form_type LIKE '13F%' AND h.shares_type = 'SH' AND IFNULL(h.put_call,'') = '' "
            "AND h.shares > 0 AND h.value_usd > 0 GROUP BY h.accession, h.cusip"):
        prices[(period, cusip)][(cik, acc)] = value / shares
    ratios: dict = defaultdict(list)
    for by_filer in prices.values():
        for (cik, acc), price in by_filer.items():
            others = {c: p for (c, _a), p in by_filer.items() if c != cik}.values()
            if len(others) >= 3 and max(others) < 1.5 * min(others):
                ratios[acc].append(price / median(others))
    return {a: (median(r), len(r)) for a, r in ratios.items()
            if len(r) >= 20 and 0.0005 < median(r) < 0.002}


def correct_13f_units(conn: sqlite3.Connection) -> list[str]:
    """Convert filings that state thousands to the dollars the SEC asks for, and say so in
    `filings.notes`. Found 2026-12-23: T. Rowe Price Investment Management, 643 rows."""
    done = []
    for acc, (ratio, n) in _thousands_filings(conn).items():
        conn.execute("UPDATE holdings SET value_usd = value_usd * 1000 WHERE accession = ?", (acc,))
        conn.execute(
            "UPDATE filings SET notes = TRIM(IFNULL(notes,'') || ' ' || ?) WHERE accession = ?",
            (f"value_usd is the filed value x 1000: the filing states thousands of dollars "
             f"(implied prices {ratio:.4f} of other filers' for {n} shared securities).", acc))
        done.append(acc)
    conn.commit()
    return done


def unvouch(conn: sqlite3.Connection, accession: str) -> None:
    """Call before the votes of a filing are deleted to be read again. When they are the newest ones
    their ids are given out anew, so the last dedupe run no longer vouches for them."""
    first, last = conn.execute("SELECT MIN(id), MAX(id) FROM votes WHERE accession = ?", (accession,)).fetchone()
    if last and last == conn.execute("SELECT MAX(id) FROM votes").fetchone()[0]:
        conn.execute("UPDATE dedupe_runs SET max_vote_id = ? WHERE max_vote_id >= ?", (first - 1, first))


def forget_filing(conn: sqlite3.Connection, accession: str) -> None:
    """Remove a filing so that it can be read again; the caller commits."""
    unvouch(conn, accession)
    for table in ("votes", "fund_series", "filings"):
        conn.execute(f"DELETE FROM {table} WHERE accession = ?", (accession,))


def duplicate_flags_stale(conn: sqlite3.Connection) -> str:
    """Empty string when every vote is covered by a dedupe run; otherwise the
    reason the is_duplicate flags may be stale (votes ingested since the last
    `glasshouse dedupe`, which would count duplicate shares twice)."""
    top = conn.execute("SELECT COALESCE(MAX(id), 0) FROM votes").fetchone()[0]
    if top == 0:
        return ""
    row = conn.execute("SELECT MAX(max_vote_id) FROM dedupe_runs").fetchone()
    covered = row[0] if row and row[0] is not None else None
    if covered is None or covered < top:
        return (f"duplicate flags may be stale: the last dedupe covered votes up to id "
                f"{covered}, the ledger's max vote id is {top}. Run `glasshouse dedupe`.")
    has_rules = "rules" in {r[1] for r in conn.execute("PRAGMA table_info(dedupe_runs)")}
    last = has_rules and conn.execute("SELECT rules FROM dedupe_runs ORDER BY id DESC LIMIT 1").fetchone()[0]
    if last != dedupe_rules():
        return "duplicate flags were set by older rules. Run `glasshouse dedupe`."
    return ""


@dataclass
class EnforcementAction:
    agency: str
    company_name: str
    resolution_type: str
    source_url: str
    action_date: str = ""
    penalty_usd: int | None = 0                 # None: the source names no amount of its own
    primary_ref: str = ""
    description: str = ""
    retrieval_date: str = ""
    source_kind: str = "live"
    is_allegation: bool = False

    def __post_init__(self) -> None:
        if self.resolution_type not in RESOLUTION_TYPES:
            raise ValueError(f"unknown resolution_type: {self.resolution_type!r}")
        if not self.source_url.startswith("https://"):
            raise ValueError(f"enforcement action requires a full source_url, got {self.source_url!r}")
        if not self.retrieval_date:
            self.retrieval_date = date.today().isoformat()
        if self.resolution_type == "allegation":
            self.is_allegation = True


def record_ingest_run(conn: sqlite3.Connection, source: str, fetched: int,
                      inserted: int, error: str = "") -> None:
    """Record one ingest run in its own short transaction, after the fetch has
    returned (no write lock is held across a network wait). A run is a success
    only if it fetched at least one record and did not error."""
    from datetime import datetime
    ok = 1 if fetched > 0 and not error else 0
    conn.execute(
        "INSERT INTO ingest_runs (source, run_at, fetched, inserted, ok, error) "
        "VALUES (?,?,?,?,?,?)",
        (source, datetime.now().astimezone().isoformat(timespec="seconds"),
         fetched, inserted, ok, error[:300]))
    conn.commit()


def backfill_filing_institutions(conn: sqlite3.Connection, institutions: dict | None = None,
                                 dry_run: bool = False) -> list[tuple[str, str, str]]:
    """Set institution_id on filings where it is NULL/'' and the CIK maps to exactly one
    registered institution. Never changes a non-empty value. Returns [(accession, cik,
    institution_id)] set (or that would be set, when dry_run). One commit."""
    from . import registry
    institutions = institutions or registry.load()
    out = []
    for acc, cik in conn.execute(
            "SELECT accession, cik FROM filings "
            "WHERE institution_id IS NULL OR institution_id = '' ORDER BY accession").fetchall():
        inst = registry.institution_for_cik(cik, institutions)
        if inst:
            out.append((acc, cik, inst))
    if dry_run:
        return out
    for acc, _cik, inst in out:
        conn.execute("UPDATE filings SET institution_id = ? WHERE accession = ? "
                     "AND (institution_id IS NULL OR institution_id = '')", (inst, acc))
    conn.commit()
    return out


# Penalty rows that may be published: a closed list of official lists whose rows name the
# penalised ORGANISATION, and only rows the latest complete read of that list still held (an
# entry the agency has withdrawn drops out). Add a source here only if both are true of it.
# Hand-typed rows, dockets, case-title indexes and sanctions lists were published until
# 2026-12 and are not: see docs/CORRECTIONS.md.
PUBLISHABLE_ENFORCEMENT_SQL = (
    "agency IN ('Federal Reserve', 'EPA (ECHO)') AND source_kind = 'live' "
    "AND resolution_type IN ('administrative_action', 'civil_violation') "
    "AND source_url LIKE 'https://%' AND retrieval_date = (SELECT MAX(latest.retrieval_date) "
    "FROM enforcement_actions latest WHERE latest.agency = enforcement_actions.agency "
    "AND latest.source_kind = 'live')")


def insert_enforcement(conn: sqlite3.Connection, actions: list[EnforcementAction]) -> int:
    """Store what a source's complete list says today. A row already on file is refreshed
    (link, wording, retrieval_date), so retrieval_date is the last day the source still
    listed it. Returns the number of NEW rows."""
    before = conn.execute("SELECT COUNT(*) FROM enforcement_actions").fetchone()[0]
    for a in actions:
        conn.execute(
            """INSERT INTO enforcement_actions
               (agency, company_name, action_date, resolution_type, penalty_usd,
                primary_ref, description, source_url, retrieval_date, source_kind,
                is_allegation)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT (agency, company_name, action_date, primary_ref) DO UPDATE SET
                 resolution_type = excluded.resolution_type, penalty_usd = excluded.penalty_usd,
                 description = excluded.description, source_url = excluded.source_url,
                 retrieval_date = excluded.retrieval_date, source_kind = excluded.source_kind,
                 is_allegation = excluded.is_allegation""",
            (a.agency, a.company_name, a.action_date, a.resolution_type,
             a.penalty_usd, a.primary_ref, a.description, a.source_url,
             a.retrieval_date, a.source_kind, int(a.is_allegation)),
        )
    conn.commit()
    return conn.execute("SELECT COUNT(*) FROM enforcement_actions").fetchone()[0] - before


def replace_enforcement_list(conn: sqlite3.Connection, agency: str,
                             actions: list[EnforcementAction], namesake=lambda name, day: False) -> int:
    """Store a source's COMPLETE list of today: what it no longer lists is `withdrawn` (kept,
    never published). A list that lacks more than a tenth (or five) of all cases it ever held is
    refused: a cut-off answer, or one that shrinks a little every day, would silently take real
    penalties back. `namesake(company, day)`: cases our OWN rules leave out by now; that they are
    missing says nothing about the source. Returns the number of NEW rows."""
    had = sum(not namesake(*case) for case in conn.execute(
        "SELECT DISTINCT company_name, COALESCE(action_date, '') FROM enforcement_actions "
        "WHERE agency = ? AND source_kind IN ('live', 'withdrawn')", (agency,)).fetchall())
    now = len({(a.company_name, a.action_date) for a in actions})
    if had - now > max(5, had // 10) or not actions:
        raise SourceError(f"{agency}: the list has {now} cases, {had} are on file. Nothing "
                         "was changed; if the source really withdrew them, look at it by hand")
    if {a.agency for a in actions} != {agency}:
        raise SourceError(f"the list is not {agency}'s")
    listed = "agency = ? AND source_kind = 'live'"
    before = conn.execute(f"SELECT COUNT(*) FROM enforcement_actions WHERE {listed}", (agency,)).fetchone()[0]
    conn.execute(f"UPDATE enforcement_actions SET source_kind = 'withdrawn' WHERE {listed}", (agency,))
    new = insert_enforcement(conn, actions)
    after = conn.execute(f"SELECT COUNT(*) FROM enforcement_actions WHERE {listed}", (agency,)).fetchone()[0]
    if gone := before + new - after:
        print(f"  {agency}: withdrawn by the source: {gone}")       # news: routine.sh repeats it
    return new


LEGACY_ACCEPTED_REPORT_TYPES = ("LEGACY_PROXYEDGE", "LEGACY_ISS", "LEGACY_ISSHTML",
                                "LEGACY_ISSUENO", "LEGACY_ISSUENO_HTML", "LEGACY_REGVOTED",
                                "LEGACY_REGVOTED_HTML", "LEGACY_FEDFLAT",
                                "LEGACY_DODGECOX")


def legacy_stale_parser_filings(conn: sqlite3.Connection) -> list[tuple]:
    """(accession, report_type) of accepted legacy filings with no legacy_parse row at the
    current `legacy_pe.PARSER_VERSION` (an older or NULL version counts as stale). The
    promotion step must refuse these: re-ingest them first. Not part of `integrity_check`
    (every filing ingested before the version existed is stale, so it would fail now)."""
    from .ingest.legacy_pe import PARSER_VERSION

    marks = ",".join("?" * len(LEGACY_ACCEPTED_REPORT_TYPES))
    rows = conn.execute(
        f"SELECT f.accession, f.report_type FROM filings f WHERE f.report_type IN ({marks}) "
        f"AND (NOT EXISTS (SELECT 1 FROM legacy_parse p WHERE p.accession = f.accession) "
        f"OR EXISTS (SELECT 1 FROM legacy_parse p WHERE p.accession = f.accession "
        f"AND p.parser_version IS NOT ?)) ORDER BY f.accession",
        (*LEGACY_ACCEPTED_REPORT_TYPES, PARSER_VERSION)).fetchall()
    return [tuple(r) for r in rows]


def promotion_blockers(conn: sqlite3.Connection) -> list[str]:
    """Reasons the promoted 2022-23 legacy votes must NOT ship or be analysed as they stand:
    an accepted legacy filing parsed by an older parser, or a legacy row whose
    management_recommendation is not FOR / AGAINST / ''. Empty = clear. Used by the release
    and `glasshouse integrity`: re-ingest the stale filings first."""
    out = []
    stale = legacy_stale_parser_filings(conn)
    if stale:
        sample = ", ".join(a for a, _ in stale[:3])
        out.append(f"{len(stale)} accepted legacy filing(s) have stale or missing parser "
                   f"version (e.g. {sample}): re-ingest them before promotion")
    bad = conn.execute(
        "SELECT COUNT(*) FROM votes WHERE legacy_format IS NOT NULL AND "
        "(management_recommendation IS NULL OR management_recommendation NOT IN "
        "('FOR','AGAINST',''))").fetchone()[0]
    if bad:
        out.append(f"{bad} legacy vote row(s) have a management_recommendation outside "
                   "FOR/AGAINST/'' (legacy_bad_management_recommendation)")
    thousands = _thousands_filings(conn)
    if thousands:
        out.append(f"13-F filing(s) {', '.join(sorted(thousands))} state values in thousands: "
                   "run `glasshouse dedupe`, which corrects and notes them")
    cheap = _penny_priced_filings(conn)
    if cheap:
        out.append(f"13-F filing(s) {', '.join(cheap)} imply a median share price below $1: they "
                   "probably state thousands, and too few other filers show who is right. Compare "
                   "the filing's own total with its text before anything is published")
    return out


def _penny_priced_filings(conn: sqlite3.Connection) -> list[str]:
    """13-F filings of 5 or more securities where the median implied price is under a dollar.
    Finds an error of units where no other filer can show it: a sole filer, or all wrong."""
    from collections import defaultdict
    from statistics import median
    prices = defaultdict(list)
    for acc, price in conn.execute(
            "SELECT h.accession, h.value_usd / h.shares FROM holdings h JOIN filings f "
            "ON f.accession = h.accession WHERE f.form_type LIKE '13F%' AND h.shares_type = 'SH' "
            "AND IFNULL(h.put_call,'') = '' AND h.shares > 0 AND h.value_usd > 0"):
        prices[acc].append(price)
    return sorted(a for a, p in prices.items() if len(p) >= 5 and median(p) < 1)


def integrity_check(conn: sqlite3.Connection) -> dict[str, list]:
    """Return {check_name: offending rows}. Empty lists everywhere = healthy.

    `quarantined` is informational (allowed in the ledger, barred from
    publication); the others are hard failures.
    """
    problems: dict[str, list] = {}

    rows = conn.execute(
        "SELECT id, agency, company_name FROM enforcement_actions "
        "WHERE source_url = '' OR retrieval_date = ''"
    ).fetchall()
    problems["enforcement_missing_provenance"] = [tuple(r) for r in rows]

    placeholders = ",".join("?" * len(RESOLUTION_TYPES))
    rows = conn.execute(
        f"SELECT id, agency, company_name, resolution_type FROM enforcement_actions "
        f"WHERE resolution_type NOT IN ({placeholders})",
        tuple(RESOLUTION_TYPES),
    ).fetchall()
    problems["enforcement_bad_resolution_type"] = [tuple(r) for r in rows]

    rows = conn.execute(
        "SELECT v.id, v.accession FROM votes v "
        "LEFT JOIN filings f ON f.accession = v.accession WHERE f.accession IS NULL"
    ).fetchall()
    problems["votes_orphaned"] = [tuple(r) for r in rows]

    # A filing with votes but no institution is invisible to every per-institution view.
    rows = conn.execute(
        "SELECT f.accession, f.cik FROM filings f "
        "WHERE (f.institution_id IS NULL OR f.institution_id = '') "
        "AND EXISTS (SELECT 1 FROM votes v WHERE v.accession = f.accession)").fetchall()
    problems["filings_with_votes_no_institution"] = [tuple(r) for r in rows]

    # Legacy rows carry the XML meaning of management_recommendation: FOR / AGAINST / ''.
    rows = conn.execute(
        "SELECT id, accession, management_recommendation FROM votes "
        "WHERE legacy_format IS NOT NULL AND (management_recommendation IS NULL "
        "OR management_recommendation NOT IN ('FOR','AGAINST',''))").fetchall()
    problems["legacy_bad_management_recommendation"] = [tuple(r) for r in rows]

    # Custody of the archive. A policy snapshot is the ONE artefact here that
    # cannot be re-fetched once its URL rots — three already have — so a missing
    # or altered file is a hard failure, not a warning. This is also what catches
    # a CI pipeline that captures bytes onto a runner and then discards them.
    import hashlib as _hashlib

    bad_custody = []
    for cid, inst, label, path_s, sha in conn.execute(
            "SELECT id, institution_id, doc_label, content_path, sha256 "
            "FROM commitments WHERE content_path != ''").fetchall():   # '' = restored without files
        fp = Path(path_s)
        if not fp.exists():
            bad_custody.append((cid, inst, label, "missing"))
            continue
        try:
            actual = _hashlib.sha256(fp.read_bytes()).hexdigest()
        except OSError as exc:
            bad_custody.append((cid, inst, label, f"unreadable: {exc}"))
            continue
        if actual != sha:
            bad_custody.append((cid, inst, label, "sha256 mismatch"))
    problems["commitments_custody"] = bad_custody

    # Dating inversion: a document cannot have been authored AFTER the capture
    # that contains it. The manager's own software wrote that date, so an
    # inversion means our lineage is wrong — not that the manager is. Currently
    # 0 of 63 datable documents; the value of the check is that it stays 0
    # without anyone remembering to look.
    from .ingest.commitments import dating_is_consistent

    problems["commitments_dating"] = [
        (cid, inst, label, created, wb)
        for cid, inst, label, created, wb in conn.execute(
            "SELECT id, institution_id, doc_label, doc_created_at, "
            "COALESCE(NULLIF(wayback_timestamp,''), replace(retrieval_date,'-','')) "
            "FROM commitments WHERE doc_created_at != ''").fetchall()
        if not dating_is_consistent(created, wb)]

    rows = conn.execute(
        "SELECT id, agency, company_name FROM enforcement_actions "
        "WHERE resolution_type = 'unverified' OR primary_ref = ''"
    ).fetchall()
    problems["quarantined"] = [tuple(r) for r in rows]

    return problems
