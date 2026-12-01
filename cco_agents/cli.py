"""Manage scoped profiles and report existing native agent usage."""
import argparse
import contextlib
import io
import sys
from pathlib import Path

from cco_analytics.cli import print_output, project_filter, selectors, run as legacy
from cco_index.sources import root_for

from . import manage, reporting
from .profiles import PROFILES, render


def add_commands(sub):
    parser = sub.add_parser("agents",help="Manage optional specialists or report recorded subagents")
    selectors(parser)
    parser.add_argument("--limit",type=int,default=25)
    parser.add_argument("--json",action="store_true")
    actions = parser.add_subparsers(dest="agent_action")
    for name in ("list","status","enable","disable","stats","audit","doctor"):
        action = actions.add_parser(name)
        action.add_argument("--json",action="store_true",default=argparse.SUPPRESS)
        if name in ("stats","audit"):
            selectors(action)
            action.add_argument("--limit",type=int,default=25)
        else:
            action.add_argument("--project",nargs="?",const=Path.cwd(),type=Path,help="Use the project scope")
        if name in ("enable","disable"):
            action.add_argument("--role",action="append",choices=tuple(PROFILES))
            action.add_argument("--dry-run",action="store_true")


def run(args,api):
    action = args.agent_action
    if action is None:
        return legacy(args)
    if action in ("stats","audit"):
        if not 1<=args.limit<=250:
            raise ValueError("--limit must be from 1 to 250")
        with reporting.open_existing(args) as db:
            project = project_filter(args.project)
            data = ({"tokens":reporting.totals(db,project,args.session),"coverage_note":reporting.COVERAGE} if action=="stats"
                    else reporting.audit(db,project,args.session,args.limit))
        print_output(data,args.json)
        return 0
    home = args.config_dir.resolve()
    root = root_for(args.project)/".claude" if args.project is not None else home
    if root.is_symlink():
        raise ValueError("Refusing a linked Claude configuration directory")
    if action in ("enable","disable"):
        roles = list(dict.fromkeys(args.role or PROFILES))
        with contextlib.redirect_stdout(io.StringIO() if args.json else sys.stderr):
            changed = manage.change(api,root,action,roles,args.dry_run)
        print_output({"changed":changed,"dry_run":args.dry_run},args.json)
        return 0
    result = manage.status(api,root)
    if args.project is not None and root!=home:
        result["inherited_global"] = manage.status(api,home)["agents"]
    if action=="list":
        result["catalog"] = [{"name":f"cco-{key}","description":value.description,
                              "definition_bytes":len(render(key))}
                             for key,value in PROFILES.items()]
    healthy = not result["recovery_pending"] and all(
        entry["state"] not in ("missing","modified","update available") for entry in result["agents"])
    if action=="doctor":
        result["healthy"] = healthy
    print_output(result,args.json)
    return 1 if action=="doctor" and not healthy else 0
