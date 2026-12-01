"""Disposable per-project metadata cache with transactional updates."""
from contextlib import contextmanager
import hashlib
import os
import json
from pathlib import Path
import sqlite3

from cco_analytics.store import configure_journal, transaction
from . import parsers, sources

APP_ID = 1128483140
MIGRATIONS = {1: (
    "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY)",
    "CREATE TABLE checkpoint(key TEXT PRIMARY KEY,value TEXT NOT NULL)",
    """CREATE TABLE files(
        id INTEGER PRIMARY KEY,path TEXT NOT NULL UNIQUE,language TEXT NOT NULL,
        size INTEGER NOT NULL,mtime INTEGER NOT NULL,ctime INTEGER NOT NULL,inode TEXT NOT NULL,
        digest TEXT NOT NULL,quality TEXT NOT NULL)""",
    """CREATE TABLE symbols(
        file INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
        name TEXT NOT NULL,qualified TEXT NOT NULL,kind TEXT NOT NULL,parent TEXT NOT NULL,
        start INTEGER NOT NULL,end INTEGER,signature TEXT NOT NULL,quality TEXT NOT NULL)""",
    """CREATE TABLE refs(
        file INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
        name TEXT NOT NULL,expression TEXT NOT NULL,kind TEXT NOT NULL,line INTEGER NOT NULL,
        column INTEGER NOT NULL,parent TEXT NOT NULL)""",
    """CREATE TABLE imports(
        file INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,module TEXT NOT NULL,
        name TEXT,alias TEXT,line INTEGER NOT NULL)""",
    """CREATE TABLE relations(
        file INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
        child TEXT NOT NULL,target TEXT NOT NULL,kind TEXT NOT NULL,line INTEGER NOT NULL)""",
    "CREATE INDEX symbol_name ON symbols(name)",
    "CREATE INDEX symbol_qualified ON symbols(qualified)",
    "CREATE INDEX reference_name ON refs(name)",
    "CREATE INDEX relation_target ON relations(target)",
    *(f"CREATE INDEX {table}_file ON {table}(file)" for table in ("symbols","refs","imports","relations")),
)}
VERSION = max(MIGRATIONS)


def location(home,root):
    key = hashlib.sha256(os.fsencode(os.path.normcase(str(root)))).hexdigest()
    return home/".cco"/"code-index"/f"{key}.sqlite3"


@contextmanager
def connect(path,root,create=False):
    if path.is_symlink():
        raise ValueError("Refusing a linked index database")
    if not path.is_file():
        if not create:
            raise ValueError("No index for this project. Run cco index build.")
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        try:
            path.touch(mode=0o600,exist_ok=False)
        except FileExistsError:
            pass
    db = sqlite3.connect(path,isolation_level=None,timeout=30)
    db.row_factory = sqlite3.Row
    db.create_function("casefold",1,str.casefold,deterministic=True)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA secure_delete=ON")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        recognized = db.execute("PRAGMA application_id").fetchone()[0] == APP_ID
        if recognized:
            configure_journal(db)
        if version!=VERSION or not recognized:
            with transaction(db):
                version = db.execute("PRAGMA user_version").fetchone()[0]
                app = db.execute("PRAGMA application_id").fetchone()[0]
                if version==0 and (app or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()):
                    raise ValueError("Index path contains another database")
                if version and (version>VERSION or app!=APP_ID):
                    raise ValueError("Unsupported code index schema")
                for revision in range(version+1,VERSION+1):
                    for sql in MIGRATIONS[revision]:
                        db.execute(sql)
                    db.execute("INSERT INTO schema_migrations VALUES (?)",(revision,))
                    db.execute(f"PRAGMA user_version={revision}")
                    if revision==1:
                        db.execute("INSERT INTO checkpoint VALUES ('root',?)",(str(root),))
                        db.execute(f"PRAGMA application_id={APP_ID}")
        if checkpoint(db,"root")!=str(root):
            raise ValueError("This index belongs to a different project")
        if not recognized:
            configure_journal(db)
        yield db
    finally:
        db.close()


def checkpoint(db,key):
    row = db.execute("SELECT value FROM checkpoint WHERE key=?",(key,)).fetchone()
    return row[0] if row else None


def head(root):
    value = sources.git(root,"rev-parse","--verify","HEAD") if (root/".git").exists() else None
    return value.decode("ascii").strip() if value else ""


def save_checkpoint(db,key,value):
    db.execute("INSERT OR REPLACE INTO checkpoint VALUES (?,?)",(key,value))


def write(db,name,lang,info,content,digest):
    size,mtime,ctime,inode = sources.signature(info)
    symbols,refs,imports,relations,quality = parsers.extract(content,lang)
    db.execute("DELETE FROM files WHERE path=?",(name,))
    file_id = db.execute("INSERT INTO files(path,language,size,mtime,ctime,inode,digest,quality) VALUES(?,?,?,?,?,?,?,?)",
                         (name,lang,size,mtime,ctime,str(inode),digest,quality)).lastrowid
    for table,rows,count in (("symbols",symbols,8),("refs",refs,6),("imports",imports,4),("relations",relations,4)):
        placeholders = ",".join("?" for _ in range(count+1))
        db.executemany(f"INSERT INTO {table} VALUES ({placeholders})",((file_id,*row) for row in rows))
    return quality


def update(db,root,include=(),exclude=(),rebuild=False,verify=False):
    counts = dict(parsed=0,reused=0,removed=0,excluded=0,parser_failures=0)
    with transaction(db):
        observed_head = head(root)
        verify = verify or observed_head!=checkpoint(db,"head")
        names = sources.files(root,include,exclude)
        old = {row["path"]:row for row in db.execute("SELECT * FROM files")}
        for name in names:
            previous = old.pop(name,None)
            try:
                _,info = sources.inspect(root,name)
                size,mtime,ctime,inode = sources.signature(info)
                stamp = (size,mtime,ctime,str(inode))
                if (previous and not rebuild and not verify and stamp==
                    tuple(previous[field] for field in ("size","mtime","ctime","inode"))):
                    counts["reused"] += 1
                    continue
                raw,info = sources.read(root,name)
            except (OSError,ValueError):
                counts["excluded"] += 1
                if previous:
                    db.execute("DELETE FROM files WHERE id=?",(previous["id"],))
                    counts["removed"] += 1
                continue
            digest = hashlib.sha256(raw).hexdigest()
            if previous and not rebuild and previous["digest"]==digest:
                size,mtime,ctime,inode = sources.signature(info)
                db.execute("UPDATE files SET size=?,mtime=?,ctime=?,inode=? WHERE id=?",
                           (size,mtime,ctime,str(inode),previous["id"]))
                counts["reused"] += 1
                continue
            quality = write(db,name,sources.language(name),info,raw,digest)
            counts["parsed"] += 1
            if quality in ("parse-error","unsupported-encoding"):
                counts["parser_failures"] += 1
        db.executemany("DELETE FROM files WHERE id=?",((row["id"],) for row in old.values()))
        counts["removed"] += len(old)
        if head(root)!=observed_head:
            raise ValueError("Git checkout changed during indexing. Retry the update.")
        save_checkpoint(db,"head",observed_head)
        save_checkpoint(db,"include",json.dumps(include))
        save_checkpoint(db,"exclude",json.dumps(exclude))
    return {**counts,**summary(db)}


def summary(db):
    return {table:db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("files","symbols","refs","imports","relations")}


def integrity(db):
    return ([row[0] for row in db.execute("PRAGMA quick_check")]==["ok"]
            and db.execute("PRAGMA foreign_key_check").fetchone() is None)
