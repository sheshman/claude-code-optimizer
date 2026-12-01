"""Opt-in wrapper and configuration commands."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time

from cco_analytics import store
from cco_analytics.cli import print_output
from . import engine, metrics, process
from .archive import Archive

COMMANDS = {"filter","run"}
SETTINGS = {
    "mode":"off","archive":False,"retention_days":3,"quota_mib":64,
    "archive_dir":str(Path.home()/".cco-output"),
}


def add_commands(sub):
    run = sub.add_parser("run", help="Run one native executable with optional output filtering")
    run.add_argument("--timeout",type=float,help="Stop the command after this many seconds")
    output = run.add_mutually_exclusive_group()
    output.add_argument("--raw",action="store_true",help="Keep both streams unchanged and inherited")
    output.add_argument("--text",action="store_true",help="Declare a noninteractive human-readable output consumer")
    run.add_argument("argv",nargs=argparse.REMAINDER,help="Use -- followed by command and arguments")
    main = sub.add_parser("filter",help="Manage opt-in terminal output filtering")
    actions = main.add_subparsers(dest="filter_action",required=True)
    for name in ("status","enable","disable","config","rules","stats","logs","clean","test","preview","benchmark"):
        command = actions.add_parser(name)
        if name!="preview":
            command.add_argument("--json",action="store_true",help="Print metadata as JSON")
        if name in ("status","enable","disable","config"):
            command.add_argument("--project",action="store_true",help="Use the current project's local override")
        if name in ("enable","preview"):
            command.add_argument("--mode",choices=engine.MODES,default="conservative")
            command.add_argument("--allow-aggressive",action="store_true",help="Explicitly approve aggressive mode")
        if name in ("enable","config"):
            command.add_argument("--archive",choices=("on","off"),help="Enable or disable persistent raw archives")
            command.add_argument("--archive-dir",type=Path)
            command.add_argument("--retention-days",type=int)
            command.add_argument("--quota-mib",type=int)
        if name=="preview":
            command.add_argument("file",type=Path)
            command.add_argument("--profile",required=True,choices=tuple(sorted(set(engine.RULES)|engine.RAW)))
            command.add_argument("--exit-code",type=int,default=0)
        if name=="logs":
            command.add_argument("id",nargs="?")
            command.add_argument("--stream",choices=("stdout","stderr"),default="stdout")
        if name=="clean":
            command.add_argument("--all",action="store_true",help="Remove all CCO archives in the effective directory")
        if name=="benchmark":
            command.add_argument("--record",help="Store synthetic comparisons in the Phase 2 benchmark database under this prefix")


def project_id(project_root=None):
    cwd = (project_root or Path.cwd()).resolve()
    root = next((entry for entry in (cwd,*cwd.parents) if (entry/".git").exists()),cwd)
    return hashlib.sha256(os.fsencode(root)).hexdigest()


def config_names(project):
    return ".cco/filter.json", f".cco/filter-projects/{project}.json"


def validate(values):
    if set(values)-set(SETTINGS) or values.get("mode") not in engine.MODES:
        raise ValueError("Invalid filter configuration")
    if type(values["archive"]) is not bool or not isinstance(values["archive_dir"],str):
        raise ValueError("Invalid output archive configuration")
    for name,top in (("retention_days",365),("quota_mib",4096)):
        if type(values[name]) is not int or not 1<=values[name]<=top:
            raise ValueError(f"{name} must be between 1 and {top}")
    if not Path(values["archive_dir"]).is_absolute():
        raise ValueError("The output archive directory must be absolute")
    return values


def settings(home, check, project=True, *, project_root=None):
    current = dict(SETTINGS)
    for name in config_names(project_id(project_root))[:2 if project else 1]:
        path = check(home,name)
        if path.exists():
            if not path.is_file() or path.stat().st_size>16384:
                raise ValueError("Invalid filter settings file")
            overrides = json.loads(path.read_bytes())
            if not isinstance(overrides,dict):
                raise ValueError("Filter settings must be a JSON object")
            current.update(overrides)
    return validate(current)


def archive_for(values, atomic, lock):
    return Archive(Path(values["archive_dir"]),values["retention_days"],values["quota_mib"]*1024*1024,atomic,lock)


def update(args, home, checked, atomic, lock):
    name = config_names(project_id())[int(args.project)]
    changes = {}
    action = args.filter_action
    if action=="enable":
        if args.mode=="aggressive" and not args.allow_aggressive:
            raise ValueError("Pass --allow-aggressive to approve aggressive mode")
        changes["mode"] = args.mode
    elif action=="disable":
        changes["mode"] = "off"
    for field in ("archive","archive_dir","retention_days","quota_mib"):
        value = getattr(args,field,None)
        if value is not None:
            changes[field] = (value=="on" if field=="archive" else str(value.expanduser().absolute()) if field=="archive_dir" else value)
    if changes:
        with lock(home,".cco/filter-config.lock"):
            target = checked(home,name)
            values = settings(home,checked,args.project)
            overrides = json.loads(target.read_bytes()) if target.exists() else {}
            values.update(changes)
            validate(values)
            if values["archive"]:
                archive_for(values,atomic,lock)
            overrides.update(changes)
            atomic(target,(json.dumps(overrides,indent=2,sort_keys=True)+"\n").encode())
    return settings(home,checked,args.project)


def safe_attachment():
    try:
        streams = (sys.stdin,sys.stdout,sys.stderr)
        if os.name=="nt":
            # MSVCRT's isatty also reports NUL and other character devices as
            # terminals. Query Win32 to identify console handles specifically.
            import ctypes
            from ctypes import wintypes
            import msvcrt

            kernel = ctypes.WinDLL("kernel32",use_last_error=True)
            console = kernel.GetConsoleMode
            console.argtypes = (wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD))
            console.restype = wintypes.BOOL
            file_type = kernel.GetFileType
            file_type.argtypes = (wintypes.HANDLE,)
            file_type.restype = wintypes.DWORD
            handles = [msvcrt.get_osfhandle(item.fileno()) for item in streams]
            mode = wintypes.DWORD()
            if any(console(handle,ctypes.byref(mode)) for handle in handles):
                return False
            # FILE_TYPE_DISK is a regular file redirection. An unknown type
            # also bypasses capture because we cannot establish its semantics.
            return all(file_type(handle) in (2,3) for handle in handles[1:])
        return not any(item.isatty() for item in streams) and not any(
            stat.S_ISREG(os.fstat(item.fileno()).st_mode) for item in streams[1:]
        )
    except (OSError,AttributeError,ValueError):
        return False


def wrap(args, home, version, atomic, lock, checked):
    if not args.argv or args.argv[0]!="--" or len(args.argv)<2:
        raise ValueError("Run one command using cco run -- COMMAND [ARGS ...]")
    if args.timeout is not None and (not math.isfinite(args.timeout) or args.timeout<=0):
        raise ValueError("Timeout must be a finite positive number")
    argv = args.argv[1:]
    family = engine.category(argv)
    try:
        values = settings(home,checked)
    except (ValueError,OSError,TypeError,KeyError):
        values = dict(SETTINGS)
    mode = values["mode"]
    reason = "off"
    capture = mode!="off" and not args.raw
    if capture:
        if not args.text:
            capture,reason = False,"no-text-consent"
        elif not safe_attachment():
            capture,reason = False,"terminal-or-redirection"
        elif not engine.eligible(argv,family):
            capture,reason = False,"unsupported"
        elif not values["archive"]:
            capture,reason = False,"archive-disabled"
        else:
            reason = "unchanged"
    elif mode!="off":
        reason = "raw-requested"
    try:
        code, streams = process.execute(argv,capture,args.timeout,sys.stdout.buffer,sys.stderr.buffer)
    except FileNotFoundError:
        print("Error: Command executable was not found",file=sys.stderr)
        return 127
    except PermissionError:
        print("Error: Command executable could not be started",file=sys.stderr)
        return 126
    duration = 0
    original_bytes = filtered_bytes = original_lines = filtered_lines = None
    if streams:
        original_bytes = filtered_bytes = sum(item.size for item in streams)
        original_lines = filtered_lines = sum(item.lines for item in streams)
        chosen = [bytes(item.data) for item in streams]
        if any(item.error or item.overflow for item in streams):
            reason = "stream-error" if any(item.error for item in streams) else "too-large"
        else:
            if code:
                reason = "nonzero"
            elif chosen[1] and not (family=="unittest" and not chosen[0]):
                reason = "diagnostic-stream"
            else:
                # unittest writes its ordinary successful report to stderr.
                channel = int(family=="unittest" and not chosen[0])
                started = time.perf_counter_ns()
                try:
                    result = engine.filter_bytes(chosen[channel],family,mode)
                    reason = result.reason
                except Exception:
                    result = None
                    reason = "filter-error"
                duration = time.perf_counter_ns()-started
                if result is not None and result.reason=="filtered":
                    try:
                        accepted = archive_for(values,atomic,lock).save(*chosen)
                    except Exception:
                        accepted = False
                    if accepted:
                        chosen[channel] = result.output
                    else:
                        reason = "archive-unavailable"
        if not any(item.overflow or item.error for item in streams):
            filtered_bytes = sum(len(data) for data in chosen)
            filtered_lines = sum(engine.line_count(data) for data in chosen)
        for item,data in zip(streams,chosen):
            if not item.overflow:
                try:
                    item.emit(data)
                except BrokenPipeError:
                    # A downstream consumer is analogous to an inherited closed pipe.
                    break
    if mode!="off":
        try:
            with store.connect(args.database or store.database_path(home)) as db:
                metrics.append(db,{"mode":mode,"category":family,"reason":reason,
                    "original_bytes":original_bytes,"filtered_bytes":filtered_bytes,
                    "original_lines":original_lines,"filtered_lines":filtered_lines,
                    "duration_ns":duration,"exit_code":code,"cco_version":version})
        except (OSError,sqlite3.Error,ValueError):
            pass  # Analytics never changes child output or status.
    return process.exit_with(code)


def run(args, version, atomic, lock, checked):
    home = args.config_dir.resolve()
    if args.command=="run":
        return wrap(args,home,version,atomic,lock,checked)
    action = args.filter_action
    if action in ("enable","disable","config"):
        payload = update(args,home,checked,atomic,lock)
    elif action in ("status","logs","clean"):
        values = settings(home,checked,getattr(args,"project",True))
        if action=="status":
            payload = {**values,"automatic_hooks":False,"capture_limit_bytes_per_stream":engine.CAP}
        else:
            archive = archive_for(values,atomic,lock)
            if action=="logs" and args.id:
                if args.json:
                    raise ValueError("Raw log retrieval produces bytes. Omit --json.")
                sys.stdout.buffer.write(archive.logs(args.id,args.stream))
                return 0
            payload = archive.logs() if action=="logs" else {"removed":archive.clean(args.all)}
    elif action=="rules":
        payload = [
            {"category":name,"policy":"recognized output only" if name in engine.RULES else "inherit unchanged"}
            for name in sorted(set(engine.RULES)|engine.RAW)
        ]
    elif action=="preview":
        if args.mode=="aggressive" and not args.allow_aggressive:
            raise ValueError("Pass --allow-aggressive to approve aggressive mode")
        with args.file.open("rb") as source:
            data = source.read(engine.CAP+1)
            if len(data)>engine.CAP:
                import shutil
                sys.stdout.buffer.write(data)
                shutil.copyfileobj(source,sys.stdout.buffer)
            else:
                sys.stdout.buffer.write(engine.filter_bytes(data,args.profile,args.mode,args.exit_code).output)
        return 0
    elif action=="stats":
        path = args.database or store.database_path(home)
        if path.exists():
            with store.connect(path) as db:
                payload = metrics.stats(db)
        else:
            payload = []
    else:
        if action=="benchmark" and args.record:
            from cco_analytics.collector import identifier
            if not identifier(args.record) or len(args.record)>70:
                raise ValueError("Use a short benchmark prefix")
            with store.connect(args.database or store.database_path(home)) as db:
                payload = metrics.suite(db,version,args.record)
        else:
            payload = metrics.suite()
        if action=="test":
            payload = {"comparisons":len(payload),"preserved":sum(
                row["result"]["critical_preserved"] and row["result"]["stderr_preserved"] and
                row["result"]["exit_code"]==row["baseline"]["exit_code"] for row in payload)}
            if payload["comparisons"]!=payload["preserved"]:
                print_output(payload,args.json)
                return 1
    print_output(payload,args.json)
    return 0
