"""Opt-in code navigation and local measurement commands."""
import json
from pathlib import Path
import sqlite3
import time

from cco_analytics import store as analytics
from cco_analytics.cli import print_output
from . import query, sources, store

COMMANDS = {"index","code"}
OPERATIONS = ("init","build","update","rebuild","status","stats","doctor","clean","remove","benchmark","hints")


def add_commands(sub):
    for name,actions in (("index",OPERATIONS),("code",("search","symbol","read","references","definitions","outline","imports","dependencies","tree"))):
        parser = sub.add_parser(name,help="Manage the local index" if name=="index" else "Navigate currently indexed code")
        choices = parser.add_subparsers(dest="index_action",required=True)
        for action in actions:
            cmd = choices.add_parser(action)
            cmd.add_argument("--project",type=Path,default=Path.cwd())
            cmd.add_argument("--index-db",type=Path,help="Use a separate cache path")
            cmd.add_argument("--json",action="store_true")
            if action in ("init","build","update","rebuild"):
                cmd.add_argument("--include",action="append",help="Override default non-sensitive exclusions for a relative glob")
                cmd.add_argument("--exclude",action="append",help="Exclude a relative glob")
                cmd.add_argument("--verify",action="store_true",help="Hash all selected files and reparse changed content only")
            if action=="benchmark":
                cmd.add_argument("--record",help="Persist offline benchmark cases as Phase 2 comparison pairs")
            if name=="code":
                cmd.add_argument("--limit",type=int,default=30)
                cmd.add_argument("--language")
                cmd.add_argument("--path",help="Scope to a repository-relative file or directory")
            if action in ("search","symbol","references","definitions","dependencies"):
                cmd.add_argument("term",nargs="?" if action=="dependencies" else None)
            if action in ("search","symbol","references","definitions"):
                cmd.add_argument("--kind")
            if action=="search":
                cmd.add_argument("--exact",action="store_true")
            if action=="references":
                cmd.add_argument("--text",action="store_true",help="Scan selected indexed files for text candidates")
            if action=="read":
                selection = cmd.add_mutually_exclusive_group(required=True)
                selection.add_argument("--file")
                selection.add_argument("--symbol")
                cmd.add_argument("--start",type=int)
                cmd.add_argument("--end",type=int)
                cmd.add_argument("--full",action="store_true")
                cmd.add_argument("--signature-only",action="store_true")
                cmd.add_argument("--related",action="store_true")


def record(args,action,elapsed,output):
    details = {"duration_ns":elapsed}
    for name in ("files","symbols","parsed","reused","removed","parser_failures","returned_bytes",
                 "returned_lines","full_file_bytes","full_file_lines"):
        value = output.get(name)
        if type(value) is int:
            details[name] = value
    if isinstance(output.get("stale"),list):
        details["stale_detected"] = len(output["stale"])
    if isinstance(output.get("matches"),list):
        details["matches"] = len(output["matches"])
    try:
        with analytics.connect(args.database or analytics.database_path(args.config_dir)) as db:
            db.execute("INSERT INTO index_runs(operation,duration_ns,metrics) VALUES (?,?,?)",
                       (action,elapsed,json.dumps(details)))
    except (sqlite3.Error,OSError,ValueError):
        pass


def recorded_stats(args):
    path = args.database or analytics.database_path(args.config_dir)
    if not path.is_file():
        return {}
    result = {}
    with analytics.connect(path) as db:
        for operation,metrics in db.execute("SELECT operation,metrics FROM index_runs"):
            row = result.setdefault(operation,{"operations":0})
            row["operations"] += 1
            for key,value in json.loads(metrics).items():
                row[key] = row.get(key,0)+value
    return result


def inspect_code(args,root,db):
    action = args.index_action
    scope = {"path":args.path,"lang":args.language,"limit":args.limit}
    if action in ("search","symbol","definitions"):
        return query.candidates(db,root,"symbols",args.term,
                                exact=action!="search" or args.exact,kind=args.kind,**scope)
    if action=="references":
        if args.text:
            if args.kind:
                raise ValueError("Text matches do not have structural kinds")
            return query.text_references(db,root,args.term,**scope)
        result = query.candidates(db,root,"refs",args.term,kind=args.kind,**scope)
        result["resolution"] = "Python syntactic observations; runtime targets are unresolved. Use --text for other languages."
        return result
    if action in ("outline","imports","dependencies"):
        table = {"outline":"symbols","imports":"imports","dependencies":"relations"}[action]
        data = query.candidates(db,root,table,getattr(args,"term",None),**scope)
        if action=="dependencies":
            data["resolution"] = "Syntactic Python bases; aliases and dynamic targets are unresolved."
        return data
    if action=="tree":
        query.current(db,root)
        clauses,values = query.scope(args.path,args.language)
        where = " WHERE "+" AND ".join(clauses) if clauses else ""
        rows = list(db.execute("SELECT f.* FROM files f"+where+" ORDER BY path LIMIT ?",(*values,args.limit+1)))
        validated = [(row,query.verify(root,row) is not None) for row in rows[:args.limit]]
        return {"matches":[{k:row[k] for k in ("path","language","size","quality")}
                           for row,valid in validated if valid],
                "stale":[row["path"] for row,valid in validated if not valid],
                "truncated":len(rows)>args.limit}
    if args.file:
        if args.signature_only or args.related:
            raise ValueError("Signature and related context require --symbol")
        return query.read_source(root,args.file,args.start,args.end,args.full)
    if args.start is not None or args.end is not None or (args.full and args.signature_only):
        raise ValueError("Use symbol scope or explicit file ranges separately")
    found = query.candidates(db,root,"symbols",args.symbol,exact=True,**scope)
    if found["stale"]:
        return {**found,"error":"Matching index locations are stale. Update the index."}
    if len(found["matches"])!=1 or found["truncated"]:
        return {**found,"error":"Choose one qualified symbol or narrow the file path."}
    target = found["matches"][0]
    output = {"symbol":target}
    if not args.signature_only:
        indexed = db.execute("SELECT * FROM files WHERE path=?",(target["path"],)).fetchone()
        raw = query.verify(root,indexed)
        if raw is None:
            return {"stale":[target["path"]],"error":"Source changed before reading. Update the index."}
        if target["end"] is None and not args.full:
            output["error"] = "Declaration candidate has no validated end line. Use --signature-only, --full or an explicit file range."
            return output
        output.update(query.read_source(root,target["path"],None if args.full else target["start"],None if args.full else target["end"],args.full,raw))
    if args.related:
        output["imports"] = query.candidates(db,root,"imports",path=target["path"],limit=args.limit)["matches"]
        output["bases"] = query.candidates(db,root,"relations",target["qualified"],path=target["path"],limit=args.limit)["matches"]
        output["related_note"] = "Check enclosing types and dynamic dispatch with the native reader or LSP when needed."
    return output


def run(args):
    root = sources.root_for(args.project)
    action = args.index_action
    if action=="hints":
        print_output({"instruction":"For targeted navigation in an opted-in project, use cco code search or the manual review Skill. Use native Read, Grep or LSP when coverage is incomplete."},args.json)
        return 0
    path = args.index_db or store.location(args.config_dir.resolve(),root)
    if any((parent/".git").exists() for parent in (path.resolve().parent,*path.resolve().parent.parents)):
        raise ValueError("Store the index database outside Git worktrees")
    if action=="benchmark":
        from .benchmark import run as compare
        print_output(compare(args),args.json)
        return 0
    if action=="read" and args.file:
        if args.signature_only or args.related:
            raise ValueError("Signature and related context require --symbol")
        started = time.perf_counter_ns()
        output = query.read_source(root,args.file,args.start,args.end,args.full)
        record(args,action,time.perf_counter_ns()-started,output)
    elif action=="status" and not path.is_file():
        output = {"project":str(root),"initialized":False,"database":str(path)}
    else:
        started = time.perf_counter_ns()
        with store.connect(path,root,create=action in ("init","build","rebuild")) as db:
            if args.command=="code":
                if not 1<=args.limit<=250:
                    raise ValueError("--limit must be from 1 to 250")
                db.execute("BEGIN")
                output = inspect_code(args,root,db)
            elif action in ("init","build","update","rebuild"):
                def patterns(option):
                    explicit = getattr(args,option)
                    return explicit if explicit is not None else json.loads(store.checkpoint(db,option) or "[]")
                includes,excludes = patterns("include"),patterns("exclude")
                if action!="init":
                    output = store.update(db,root,includes,excludes,action=="rebuild",args.verify)
                else:
                    with analytics.transaction(db):
                        store.save_checkpoint(db,"include",json.dumps(includes))
                        store.save_checkpoint(db,"exclude",json.dumps(excludes))
                    output = {"initialized":True,"project":str(root)}
            elif action in ("status","stats","doctor"):
                output = {"project":str(root),"initialized":True,"built":store.checkpoint(db,"head") is not None,
                          "revision_changed":store.checkpoint(db,"head")!=store.head(root),
                          "schema":store.VERSION,"database_bytes":path.stat().st_size,**store.summary(db)}
                if action=="stats":
                    output["all_local_index_metrics"] = recorded_stats(args)
                if action=="doctor":
                    output["healthy"] = store.integrity(db)
                    if not output["healthy"]:
                        output["error"] = "Index failed integrity check. Rebuild using a separate --index-db path."
            elif action=="clean":
                db.execute("VACUUM")
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                output = {"database_bytes":path.stat().st_size}
            else:
                with analytics.transaction(db):
                    db.execute("DELETE FROM files")
                    db.execute("DELETE FROM checkpoint WHERE key<>'root'")
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                output = {"removed":True,"project":str(root)}
        if args.command=="code" or action in ("build","update","rebuild"):
            record(args,action,time.perf_counter_ns()-started,output)
    if not args.json and "text" in output:
        print(output["text"],end="" if output["text"].endswith("\n") else "\n")
        extra = {key:value for key,value in output.items() if key!="text"}
        print_output(extra,False)
    else:
        print_output(output,args.json)
    return 1 if output.get("error") else 0
