"""Explicit CLI recommendations and local profile management."""
import json
from pathlib import Path
import sqlite3
import time

from cco_analytics import store
from cco_analytics.cli import print_output
from cco_analytics.collector import identifier
from cco_index.sources import root_for
from . import engine, metrics, state


def add_commands(sub):
    parser = sub.add_parser("routing",help="Local task and model recommendations")
    actions = parser.add_subparsers(dest="routing_action",required=True)
    for name in ("status","enable","disable","profiles","config","recommend","explain","stats","benchmark"):
        args = actions.add_parser(name)
        args.add_argument("--project",type=Path,default=Path.cwd(),help="Project directory")
        args.add_argument("--json",action="store_true")
        if name in ("enable","disable","config"):
            args.add_argument("--scope",choices=("global","project"),default="project")
        if name=="config":
            args.add_argument("--profile",choices=tuple(engine.PROFILES))
            args.add_argument("--model-approval",choices=("on","off"))
            args.add_argument("--rules",type=Path,help="Local JSON mapping from task kind to a custom rule")
        if name in ("recommend","explain"):
            args.add_argument("--kind",choices=engine.KINDS,default="unknown")
            args.add_argument("--risk",choices=engine.RISKS,default="unknown")
            args.add_argument("--complexity",choices=engine.COMPLEXITIES,default="unknown")
            args.add_argument("--scope",choices=engine.SCOPES,default="unknown",help="Scope of the task")
            for flag in ("read-only","independent-review","large-output","resume"):
                args.add_argument("--"+flag,action="store_true")
            args.add_argument("--session",help="Use already-collected history for this local session")
            args.add_argument("--approve-model",choices=engine.MODELS[1:],help="Approve only this exact suggested alias")
            args.add_argument("--index-db",type=Path)
        if name=="benchmark":
            args.add_argument("--record",help="Store synthetic comparisons in the existing benchmark table")


def run(args,api):
    action = args.routing_action
    root = root_for(args.project)
    home = args.config_dir.resolve()
    database = args.database or store.database_path(home)
    if action=="profiles":
        output = [{"profile":key,"behavior":value} for key,value in engine.PROFILES.items()]
    elif action=="stats":
        output = metrics.stats(database)
    elif action=="benchmark":
        if args.record:
            if not identifier(args.record) or len(args.record)>70:
                raise ValueError("Use a short benchmark prefix")
            with store.connect(database) as db, store.transaction(db):
                output = metrics.suite(db,args.record)
        else:
            output = metrics.suite()
    else:
        if action in ("enable","disable"):
            state.change(api,home,root,args.scope,{"enabled":action=="enable"})
        elif action=="config":
            changes = {}
            if args.profile:
                changes["profile"] = args.profile
            if args.model_approval is not None:
                changes["model_approval"] = args.model_approval=="on"
            if args.rules:
                with args.rules.open("rb") as stream:
                    raw = stream.read(16385)
                if len(raw)>16384:
                    raise ValueError("Custom rules exceed 16 KiB")
                changes["rules"] = json.loads(raw)
            if changes:
                state.change(api,home,root,args.scope,changes)
        config = state.settings(api,home,root)
        if action in ("recommend","explain"):
            if args.session is not None and not identifier(args.session):
                raise ValueError("Use a valid local session identifier")
            started = time.perf_counter_ns()
            task = engine.Task(args.kind,args.risk,args.complexity,args.scope,args.read_only,
                               args.independent_review,args.large_output,args.resume)
            history = state.observed(database,args.session) if config["enabled"] else engine.History()
            availability = (state.inventory(api,home,root,task,config,history,args.index_db)
                            if config["enabled"] else engine.Available())
            output = engine.decide(task,config,availability,history,args.approve_model)
            if action=="recommend" and config["enabled"]:
                try:
                    with store.connect(database) as db:
                        metrics.record(db,task,output,time.perf_counter_ns()-started)
                except (sqlite3.Error,OSError,ValueError):
                    output["analytics_note"] = "Decision could not be recorded locally."
        else:
            output = {**config,"scope_precedence":["defaults","global","project"],
                      "automatic_model_change":False}
    print_output(output,args.json)
    return 0
