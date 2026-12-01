"""Private SQLite storage and versioned schema."""

from contextlib import contextmanager
from pathlib import Path
import os
import shutil
import secrets
import sqlite3
import tempfile


TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
SCHEMA = (
    """CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY)""",
    """CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
    """CREATE TABLE import_sources(
        id INTEGER PRIMARY KEY, root TEXT NOT NULL, path TEXT NOT NULL,
        identity TEXT NOT NULL, offset INTEGER NOT NULL DEFAULT 0,
        fingerprint TEXT, size INTEGER NOT NULL DEFAULT 0, mtime INTEGER NOT NULL DEFAULT 0,
        malformed INTEGER NOT NULL DEFAULT 0, ignored INTEGER NOT NULL DEFAULT 0,
        partial INTEGER NOT NULL DEFAULT 0, missing INTEGER NOT NULL DEFAULT 0,
        UNIQUE(root,path))""",
    """CREATE TABLE events(
        source INTEGER NOT NULL REFERENCES import_sources(id) ON DELETE CASCADE,
        offset TEXT NOT NULL, session TEXT NOT NULL, parent TEXT, project TEXT,
        kind TEXT NOT NULL, stamp TEXT, identity TEXT NOT NULL, request TEXT, message TEXT,
        model TEXT, tool TEXT, subject TEXT, detail TEXT, bytes INTEGER, lines INTEGER,
        input_tokens INTEGER, output_tokens INTEGER, cache_creation_input_tokens INTEGER,
        cache_read_input_tokens INTEGER, PRIMARY KEY(source,offset)) WITHOUT ROWID""",
    """CREATE INDEX event_session ON events(session,kind,identity)""",
    """CREATE INDEX event_request ON events(message,request) WHERE kind='assistant'""",
    """CREATE INDEX event_project ON events(project,stamp)""",
    """CREATE VIEW observations AS
        SELECT * FROM (SELECT events.*, row_number() OVER (
            PARTITION BY session,kind,identity ORDER BY source,CAST(offset AS INTEGER),offset) AS rank FROM events)
        WHERE rank=1""",
    """CREATE VIEW requests AS WITH aliases AS (
        SELECT message,min(request) AS request
        FROM events WHERE kind='assistant' AND message IS NOT NULL AND request IS NOT NULL
        GROUP BY message HAVING count(DISTINCT request)=1
    ), samples AS (
        SELECT e.*, coalesce('r:'||e.request,'r:'||a.request,'m:'||e.message) AS request_key
        FROM events AS e LEFT JOIN aliases AS a ON e.request IS NULL AND e.message=a.message
        WHERE e.kind='assistant' AND (e.request IS NOT NULL OR e.message IS NOT NULL)
    ), measured AS (
        SELECT request_key,min(coalesce(stamp,'~')||'|'||session) AS owner,
            min(stamp) AS stamp,CASE WHEN count(DISTINCT model)=1 THEN min(model) END AS model,
            max(input_tokens) AS input_tokens,max(output_tokens) AS output_tokens,
            max(cache_creation_input_tokens) AS cache_creation_input_tokens,
            max(cache_read_input_tokens) AS cache_read_input_tokens
        FROM samples GROUP BY request_key
    ) SELECT substr(owner,instr(owner,'|')+1) AS session,request_key AS request,
        stamp,model,input_tokens,output_tokens,cache_creation_input_tokens,cache_read_input_tokens
        FROM measured""",
    """CREATE VIEW sessions AS
        SELECT session,max(parent) AS parent,max(project) AS project,min(stamp) AS started,
        max(stamp) AS ended,round((julianday(max(stamp))-julianday(min(stamp)))*86400,3) AS duration_seconds
        FROM events GROUP BY session""",
    """CREATE VIEW projects AS SELECT DISTINCT project FROM sessions WHERE project IS NOT NULL""",
    """CREATE TABLE benchmark_runs(
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, mode TEXT NOT NULL
        CHECK(mode IN ('baseline','optimized')), session TEXT NOT NULL,
        conditions TEXT NOT NULL, configuration TEXT NOT NULL, metrics TEXT NOT NULL,
        synthetic INTEGER NOT NULL CHECK(synthetic IN (0,1)), UNIQUE(name,mode,session))""",
)
OUTPUT_SCHEMA = (
    """CREATE TABLE filter_runs(
        id INTEGER PRIMARY KEY, created TEXT NOT NULL, mode TEXT NOT NULL,
        category TEXT NOT NULL, reason TEXT NOT NULL,
        original_bytes INTEGER, filtered_bytes INTEGER,
        original_lines INTEGER, filtered_lines INTEGER,
        duration_ns INTEGER NOT NULL, exit_code INTEGER NOT NULL, cco_version TEXT NOT NULL)""",
)
INDEX_METRICS_SCHEMA = (
    """CREATE TABLE index_runs(
        id INTEGER PRIMARY KEY,operation TEXT NOT NULL,duration_ns INTEGER NOT NULL,metrics TEXT NOT NULL)""",
)
ROUTING_SCHEMA = (
    """CREATE TABLE routing_decisions(
        id INTEGER PRIMARY KEY,profile TEXT NOT NULL,kind TEXT NOT NULL,
        risk TEXT NOT NULL,complexity TEXT NOT NULL,scope TEXT NOT NULL,
        decision TEXT NOT NULL,elapsed_ns INTEGER NOT NULL)""",
    "CREATE INDEX routing_events_parent ON events(parent)",
)
QUALITY_SCHEMA = (
    """CREATE TABLE quality_runs(
        id INTEGER PRIMARY KEY, project TEXT NOT NULL, kind TEXT NOT NULL,
        status TEXT NOT NULL, profile TEXT NOT NULL, results TEXT NOT NULL)""",
    "CREATE INDEX quality_runs_project ON quality_runs(project,id)",
    """CREATE TABLE quality_comparisons(
        baseline INTEGER NOT NULL REFERENCES benchmark_runs(id) ON DELETE CASCADE,
        optimized INTEGER NOT NULL REFERENCES benchmark_runs(id) ON DELETE CASCADE,
        outcome TEXT NOT NULL, PRIMARY KEY(baseline, optimized))""",
)
MIGRATIONS = {1: SCHEMA, 2: OUTPUT_SCHEMA, 3: INDEX_METRICS_SCHEMA, 4: ROUTING_SCHEMA, 5: QUALITY_SCHEMA}
VERSION = max(MIGRATIONS)
APPLICATION_ID = 1128484673


def database_path(home):
    return home / ".cco" / "analytics.sqlite3"


def private_file(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Refusing a symbolic link for the analytics database")
    try:
        path.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        pass


def configure_journal(db):
    # Older bundled SQLite releases can corrupt a WAL under a concurrent
    # checkpoint/reset race. Rollback journaling preserves safe concurrency.
    version = sqlite3.sqlite_version_info
    patched = (version >= (3,51,3) or
               version[:2] == (3,50) and version >= (3,50,7) or
               version[:2] == (3,44) and version >= (3,44,6))
    mode = "wal" if patched else "delete"
    if db.execute("PRAGMA journal_mode").fetchone()[0] != mode:
        if db.execute(f"PRAGMA journal_mode={mode}").fetchone()[0] != mode:
            raise ValueError("Could not configure a safe SQLite journal mode")


@contextmanager
def connect(path):
    if sqlite3.sqlite_version_info < (3, 25, 0):
        raise ValueError("Analytics requires SQLite 3.25 or newer")
    private_file(path)
    db = sqlite3.connect(path, timeout=30, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        recognized = db.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID
        if recognized:
            configure_journal(db)
        migrate(db)
        if not recognized:
            configure_journal(db)
        yield db
    finally:
        db.close()


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def migrate(db):
    if (db.execute("PRAGMA user_version").fetchone()[0] == VERSION
        and db.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID):
        return
    with transaction(db):
        version = db.execute("PRAGMA user_version").fetchone()[0]
        application = db.execute("PRAGMA application_id").fetchone()[0]
        if version == 0:
            if application or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                raise ValueError("A non-CCO database already exists at the analytics path")
        elif version > VERSION or application != APPLICATION_ID:
            raise ValueError("Unsupported analytics database version or application ID")
        for target in range(version+1, VERSION+1):
            for statement in MIGRATIONS[target]:
                db.execute(statement)
            if target == 1:
                db.execute("INSERT INTO metadata VALUES ('fingerprint_key',?)", (secrets.token_hex(32),))
                db.execute(f"PRAGMA application_id={APPLICATION_ID}")
            db.execute("INSERT INTO schema_migrations VALUES (?)", (target,))
            db.execute(f"PRAGMA user_version={target}")


def integrity(db, version=VERSION):
    return (
        [row[0] for row in db.execute("PRAGMA quick_check")] == ["ok"]
        and db.execute("PRAGMA foreign_key_check").fetchone() is None
        and db.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == version
    )


def transfer(path, snapshot, restore=False):
    """Copy through SQLite so commits and WAL remain consistent for readers."""
    if snapshot.resolve() == path.resolve():
        raise ValueError("Choose a separate analytics snapshot path")
    if restore:
        if not snapshot.is_file():
            raise ValueError("Analytics snapshot does not exist")
        uri = snapshot.resolve().as_uri() + "?mode=ro"
        source = sqlite3.connect(uri, uri=True)
        try:
            source.execute("PRAGMA trusted_schema=OFF")
            version = source.execute("PRAGMA user_version").fetchone()[0]
            if (source.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                or version not in MIGRATIONS or not integrity(source,version)):
                raise ValueError("Invalid or incompatible analytics snapshot")
            # An unrecognized destination is rejected before any replacement.
            # A damaged CCO database can be recovered under a new --database path.
            with connect(path) as target:
                source.backup(target)
                configure_journal(target)
                migrate(target)
        finally:
            source.close()
        return
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=snapshot.parent) as folder:
        temp = Path(folder) / "snapshot.sqlite3"
        private_file(temp)
        with connect(path) as source:
            if not integrity(source):
                raise ValueError("Analytics database failed the integrity check")
            target = sqlite3.connect(temp)
            try:
                source.backup(target)
                target.execute("PRAGMA journal_mode=DELETE")
            finally:
                target.close()
        # Exclusive creation without overwriting an existing backup or symlink.
        private_copy(temp, snapshot)


def private_copy(source, destination):
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as output, source.open("rb") as data:
            shutil.copyfileobj(data, output)
            output.flush()
            os.fsync(output.fileno())
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
