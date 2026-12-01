"""Quality policies, explicit checks and sanitized local reports."""

import json
from pathlib import Path
import sqlite3

from cco_analytics import benchmark, store
from cco_analytics.cli import print_output
from cco_analytics.collector import identifier
from cco_routing import state

from . import engine


def add_commands(sub):
    parser = sub.add_parser("quality", help="Deterministic project checks and quality gates")
    actions = parser.add_subparsers(dest="quality_action", required=True)
    for name in ("status", "check", "config", "gate", "report", "compare", "doctor"):
        args = actions.add_parser(name)
        args.add_argument("--project", type=Path, default=Path.cwd())
        args.add_argument("--json", action="store_true")
        if name == "config":
            args.add_argument("--scope", choices=("global", "project"), default="project")
            args.add_argument("--policy", type=Path, help="Replace this scope's quality policy with a JSON file")
        if name in ("check", "gate"):
            args.add_argument("--run", action="append", choices=engine.GUARDED, default=[],
                              help="Approve execution of this discovered check in this invocation")
            args.add_argument("--baseline", type=positive, help="Prior quality report ID from the same project")
            args.add_argument("--profile", choices=engine.PROFILES)
            args.add_argument("--affected-feature", choices=engine.FEATURES,
                              help="Feature to temporarily bypass if a quality issue is confirmed")
            args.add_argument("--no-record", action="store_true")
        if name == "check":
            args.add_argument("--only", action="append", choices=engine.CHECKS)
        if name == "report":
            args.add_argument("--id", type=positive)
        if name == "compare":
            args.add_argument("name", nargs="?", help="Previously recorded Phase 2 benchmark name")
            args.add_argument("--baseline", type=positive)
            args.add_argument("--optimized", type=positive)


def positive(value):
    number = int(value)
    if number < 1:
        raise ValueError("Use a positive report or benchmark ID")
    return number


def policy_paths(root):
    return (".cco/quality/settings.json", f".cco/quality/projects/{state.key(root)}.json")


def read_policy(path):
    with path.open("rb") as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError("Quality policy exceeds 16 KiB")
    try:
        return engine.config(json.loads(raw, object_pairs_hook=engine.unique_keys))
    except (ValueError, UnicodeError) as error:
        raise ValueError("Invalid quality policy") from error


def settings(api, home, root):
    result = dict(engine.DEFAULT)
    for name in policy_paths(root):
        path = api.checked(home, name)
        if path.exists():
            if not path.is_file():
                raise ValueError("Quality policy must be a regular file")
            result.update(read_policy(path))
    return result


def reports(db, project, report_id=None):
    # Only categorical results, numeric counts and timing are ever stored here.
    if report_id is not None:
        row = db.execute("SELECT * FROM quality_runs WHERE project=? AND id=?", (project, report_id)).fetchone()
        if row is None:
            raise ValueError("Quality report not found in this project")
        return decode(row)
    return [decode(row) for row in db.execute(
        "SELECT * FROM quality_runs WHERE project=? ORDER BY id DESC LIMIT 50", (project,))]


def decode(row):
    return {"id": row["id"], "status": row["status"], "profile": row["profile"],
            "kind": row["kind"], "checks": json.loads(row["results"])}


def get_profile(api, home, root):
    try:
        return state.settings(api, home, root)["profile"]
    except (OSError, ValueError):
        return "unknown"


def run(args, api):
    home = args.config_dir.resolve()
    # Keep package-level checks scoped to the requested directory in monorepos.
    root = args.project.resolve()
    if not root.is_dir():
        raise ValueError("Choose an existing project directory")
    database = args.database or store.database_path(home)
    project = state.key(root)
    action = args.quality_action
    exit_code = 0
    if action == "config" and args.policy:
        payload = read_policy(args.policy)
        with api.lock(home, ".cco/quality/settings.lock"):
            path = api.checked(home, policy_paths(root)[args.scope == "project"])
            api.atomic(path, api.json_bytes(payload))
    policy = settings(api, home, root)
    if action in ("status", "config", "doctor"):
        output = {"policy": policy, "supported_checks": engine.CHECKS, "manual_execution": engine.GUARDED}
        if action == "doctor":
            names = engine.inventory(root)
            output["git_inventory_available"] = names is not None
            output["discovered_tools"] = {
                check: {"tool": Path(command[0]).name, "available": engine.available(command, root)}
                for check, command in engine.discover(root, names).items()
            }
    elif action == "report":
        if not database.exists() and not database.is_symlink() and args.id is None:
            output = []
        else:
            with store.connect(database) as db:
                output = reports(db, project, args.id)
    elif action == "compare":
        if args.name is None:
            output = benchmark.historical_quality()
        else:
            if not identifier(args.name):
                raise ValueError("Use a valid benchmark name")
            with store.connect(database) as db:
                output = benchmark.compare_quality(db, args.name, args.baseline, args.optimized)
    else:
        baseline = None
        if args.baseline:
            with store.connect(database) as db:
                baseline = reports(db, project, args.baseline)["checks"]
        checks = tuple(dict.fromkeys(getattr(args, "only", None) or engine.CHECKS))
        results = engine.run(root, policy, args.run, baseline, checks)
        status = engine.aggregate(results, policy["required"] if action == "gate" else ())
        if action == "gate" and policy["mandatory"] and status in ("FAIL", "NOT VERIFIED"):
            exit_code = 1
        output = {"schema": 1, "kind": action, "status": status,
                  "profile": args.profile or get_profile(api, home, root),
                  "checks": [result.output() for result in results],
                  "fallback": engine.fallback(results, args.affected_feature)}
        if not args.no_record:
            try:
                with store.connect(database) as db, store.transaction(db):
                    row = db.execute("INSERT INTO quality_runs(project,kind,status,profile,results) VALUES(?,?,?,?,?)",
                                     (project, action, status, output["profile"], json.dumps(output["checks"])))
                    output["id"] = row.lastrowid
            except (OSError, sqlite3.Error, ValueError):
                output["analytics_note"] = "Quality results could not be saved locally."
    print_output(output, args.json)
    return exit_code
