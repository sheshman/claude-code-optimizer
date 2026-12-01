"""Analytics command registration and output formatting."""

import csv
import json
import itertools
from pathlib import Path
import secrets
import sys

from . import benchmark, collector, reporting, store

COMMANDS = {"collect","stats","audit","sessions","projects","models","tools","agents","benchmark","export","analytics-backup","analytics-restore"}


def output_option(parser):
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")


def selectors(parser):
    parser.add_argument("--project", nargs="?", const=".", metavar="PATH", help="Filter by project path")
    parser.add_argument("--session", metavar="ID", help="Filter by session and its subagents")


def add_commands(sub):
    collect = sub.add_parser("collect", help="Import local transcript metadata")
    mode = collect.add_mutually_exclusive_group()
    mode.add_argument("--incremental", action="store_true", help="Read new records (the default)")
    mode.add_argument("--full", action="store_true", help="Reprocess all currently available sources")
    collect.add_argument("--source", type=Path, help="Claude projects directory")
    output_option(collect)
    stats = sub.add_parser("stats", help="Report recorded token usage")
    period = stats.add_mutually_exclusive_group()
    for value in ("today","week","month"):
        period.add_argument("--"+value, dest="period", action="store_const", const=value, help="Restrict to the current UTC "+value)
    stats.add_argument("--group-by", choices=tuple(reporting.GROUPS), help="Group and rank by recorded activity")
    for field in ("project","session","model"):
        stats.add_argument("--"+field, nargs="?", const="", metavar="VALUE", help="Filter by value or group when omitted")
    stats.add_argument("--limit", type=int, default=25, help="Maximum grouped rows")
    output_option(stats)
    audit = sub.add_parser("audit", help="Report context signals and measurement coverage")
    selectors(audit)
    audit.add_argument("legacy_project", nargs="?", type=Path, help="Project directory")
    output_option(audit)
    for command in ("sessions","projects","models","tools","agents"):
        action = sub.add_parser(command, help=f"Report recorded {command}")
        selectors(action)
        action.add_argument("--limit", type=int, default=25)
        output_option(action)
    bench = sub.add_parser("benchmark", help="Compare locally recorded session runs")
    actions = bench.add_subparsers(dest="action")
    for name in ("baseline","optimized","report","compare"):
        action = actions.add_parser(name)
        action.add_argument("name")
        if name in ("baseline","optimized"):
            action.add_argument("session")
            action.add_argument("metadata", type=Path)
        if name == "compare":
            action.add_argument("--baseline", type=int)
            action.add_argument("--optimized", type=int)
        output_option(action)
    export = sub.add_parser("export", help="Export observations as JSON or CSV")
    selectors(export)
    export.add_argument("--format", required=True, choices=("json","csv"))
    export.add_argument("--group-by", choices=tuple(reporting.GROUPS), default="session")
    export.add_argument("--anonymize", action="store_true", help="Pseudonymize path and session identifiers per export")
    for cmd in ("analytics-backup","analytics-restore"):
        action = sub.add_parser(cmd, help="Copy a validated local analytics snapshot")
        action.add_argument("snapshot", type=Path)
        output_option(action)


def project_filter(value):
    if value is None or value == "":
        return None
    normalized = collector.project_path(str(value))
    return normalized if normalized else str(Path(value).resolve())


def print_output(payload, json_output):
    if json_output:
        print(json.dumps(payload, ensure_ascii=True, allow_nan=False))
        return
    if isinstance(payload,list):
        if not payload:
            print("No matching observations.")
        for row in payload:
            print("  ".join(f"{key}={value if value is not None else 'unavailable'}" for key,value in row.items()))
    elif isinstance(payload,dict):
        for key,value in payload.items():
            print(key.replace("_"," ").capitalize(), "—", json.dumps(value,ensure_ascii=True) if isinstance(value,(dict,list)) else value)


def audit_inventory(path):
    values = {}
    for name in ("CLAUDE.md",".ai/PROJECT_STATE.md",".claude/CLAUDE.md"):
        file = path / name
        try:
            size = file.stat().st_size if file.is_file() and not file.is_symlink() else None
        except OSError:
            size = None
        values[name] = {"bytes":size,"potentially_large":size>=16384 if size is not None else None}
    return values


def export_rows(db, args, project):
    key = secrets.token_bytes(32)
    rows = reporting.usage(db,args.group_by,project,args.session)
    if args.format=="json":
        print("[",end="")
    writer = None
    first = True
    for row in rows:
        if args.anonymize:
            if args.group_by in ("project","session","request") and row["bucket"] is not None:
                row["bucket"] = collector.fingerprint(key,row["bucket"])[:24]
            row = reporting.redact(row,key)
        if args.format=="csv":
            if writer is None:
                writer = csv.DictWriter(sys.stdout,tuple(row),lineterminator="\n")
                writer.writeheader()
            writer.writerow(row)
        else:
            print("" if first else ",",json.dumps(row,ensure_ascii=True),sep="",end="")
        first = False
    if args.format=="json":
        print("]")
    elif writer is None:
        field_names = ["bucket",*(("session","request","model","stamp") if args.group_by=="request" else ()),
                       "requests",*(name for item in store.TOKEN_FIELDS for name in (item,item+"_samples","average_"+item)),
                       *(("project_id",) if args.group_by=="project" else ()), "recorded_token_sum"]
        csv.writer(sys.stdout,lineterminator="\n").writerow(field_names)


def run(args):
    path = args.database or store.database_path(args.config_dir)
    command = args.command
    json_output = getattr(args,"json",False)
    if command in ("analytics-backup","analytics-restore"):
        if command=="analytics-backup" and not path.is_file():
            raise ValueError("No analytics database; run cco collect first")
        store.transfer(path,args.snapshot,command=="analytics-restore")
        print_output({"snapshot":str(args.snapshot),"operation":command},json_output)
        return 0
    if command=="benchmark" and not args.action:
        raise ValueError("Choose benchmark baseline, optimized, compare or report. See cco benchmark --help.")
    project = project_filter(getattr(args,"project",None))
    session = getattr(args,"session",None)
    if command=="audit":
        if args.legacy_project and (project or session):
            raise ValueError("Use a positional project path or --project/--session")
        if not project and not session:
            project = str((args.legacy_project or Path.cwd()).resolve())

    limit = getattr(args,"limit",25)
    if limit < 1:
        raise ValueError("--limit must be positive")
    with store.connect(path) as db:
        if command=="collect":
            source = args.source or args.config_dir / "projects"
            output = collector.collect(db,source,args.full)
        elif command=="stats":
            groups = [name for name in ("project","session","model") if getattr(args,name)==""]
            if len(groups)+(args.group_by is not None)>1:
                raise ValueError("Choose a single grouping")
            group = args.group_by or (groups[0] if groups else None)
            output = list(reporting.usage(db,group,project,session or None,args.model or None,args.period,limit))
        elif command=="audit":
            output = reporting.context(db,project,session)
            if project:
                output["instruction_inventory"] = audit_inventory(Path(project))
        elif command=="export":
            export_rows(db,args,project)
            return 0
        elif command=="benchmark":
            if args.action=="report":
                output = benchmark.report(db,args.name)
            elif args.action=="compare":
                output = benchmark.compare(db,args.name,args.baseline,args.optimized)
                print_output(output,json_output)
                return 0 if output["comparable"] else 2
            else:
                if args.metadata.stat().st_size>1024*1024:
                    raise ValueError("Benchmark metadata exceeds 1 MiB")
                output = benchmark.record(db,args.name,args.action,args.session,json.loads(args.metadata.read_bytes()))
        elif command in ("projects","models"):
            output = list(reporting.usage(db,command[:-1],project,session,limit=limit))
        else:
            rows = reporting.tools(db,project,session) if command=="tools" else reporting.sessions(db,project,session,command=="agents")
            output = list(itertools.islice(rows,limit))
    print_output(output,json_output)
    return 0
