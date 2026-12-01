"""Read local feature inventory and maintain private CCO routing settings."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from cco_agents import manage
from cco_analytics import store as analytics
from cco_filter import cli as filter_cli
from cco_index import store as index_store
from .engine import Available, History, ROLE, validate_config

DEFAULT = {"enabled":False,"profile":"quality-first","model_approval":False,"rules":{}}
GLOBAL = ".cco/routing/settings.json"


def key(root):
    return hashlib.sha256(os.fsencode(os.path.normcase(str(root)))).hexdigest()


def names(root):
    return GLOBAL,f".cco/routing/projects/{key(root)}.json"


def read_config(path):
    if not path.exists():
        return {}
    if not path.is_file():
        raise ValueError("Routing configuration must be a regular file")
    with path.open("rb") as stream:
        data = stream.read(16385)
    if len(data)>16384:
        raise ValueError("Routing configuration exceeds 16 KiB")
    return validate_config(json.loads(data))


def settings(api,home,root):
    merged = dict(DEFAULT)
    for name in names(root):
        record = read_config(api.checked(home,name))
        merged["rules"] = {**merged["rules"],**record.pop("rules",{})}
        merged.update(record)
    return merged


def change(api,home,root,scope,changes):
    name = names(root)[scope=="project"]
    with api.lock(home,".cco/routing/settings.lock"):
        path = api.checked(home,name)
        data = read_config(path)
        data.update(changes)
        api.atomic(path,api.json_bytes(validate_config(data)))


def connection(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Local database is unavailable")
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)


def inventory(api,home,root,task,config,history,index_db=None):
    memory = idx = filtered = specialist = False
    if task.resume:
        try:
            memory = api.checked(root,".ai/PROJECT_STATE.md").is_file()
        except (OSError,ValueError):
            pass
    rule = config["rules"].get(task.kind,{}) if config["profile"]=="custom" else {}
    if rule.get("method","code-index" if task.scope in ("module","repository") else "direct")=="code-index":
        path = index_db or index_store.location(home,root)
        try:
            with closing(connection(path)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                idx = (
                    db.execute("PRAGMA application_id").fetchone()[0]==index_store.APP_ID
                    and index_store.checkpoint(db,"root")==str(root)
                    and index_store.checkpoint(db,"head") is not None
                    and db.execute("SELECT 1 FROM files LIMIT 1").fetchone() is not None
                )
        except (ValueError,OSError,sqlite3.Error):
            pass
    if task.kind in ("test","build") and (task.large_output or history.largest_output_bytes>=65536):
        try:
            opts = filter_cli.settings(home,api.checked,project_root=root)
            filtered = opts["mode"]!="off" and opts["archive"]
            if filtered:
                filter_cli.archive_for(opts,api.atomic,api.lock)
        except (ValueError,OSError,KeyError,TypeError):
            filtered = False
    if (task.independent_review and ROLE.get(task.kind) and task.complexity not in ("simple","unknown")
        and task.scope!="unknown" and not history.subagent_calls):
        name = "cco-"+ROLE[task.kind]
        try:
            local = api.checked(root,".claude")
            local_status = next(item["state"] for item in manage.status(api,local)["agents"] if item["name"]==name)
            global_status = next(item["state"] for item in manage.status(api,home)["agents"] if item["name"]==name)
            specialist = local_status=="enabled" or local_status=="inactive" and global_status=="enabled"
        except (ValueError,OSError,KeyError,TypeError):
            pass
    return Available(memory,idx,filtered,specialist)


def observed(path,session):
    if session is None:
        return History()
    try:
        with closing(connection(path)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            if db.execute("PRAGMA application_id").fetchone()[0]!=analytics.APPLICATION_ID:
                return History()
            row = db.execute("""
                SELECT count(CASE WHEN kind='tool_call' THEN 1 END),
                       coalesce(max(bytes),0),
                       count(CASE WHEN kind='tool_call' AND tool IN ('Task','Agent') THEN 1 END)
                FROM (
                    SELECT kind,max(bytes) AS bytes,max(tool) AS tool
                    FROM events WHERE session=? OR parent=?
                    GROUP BY session,kind,identity
                )
            """,(session,session)).fetchone()
            return History(*row)
    except (sqlite3.Error,ValueError,OSError):
        return History()
