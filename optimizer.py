#!/usr/bin/env python3
"""Local Claude Code workflow and project memory tools."""

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sqlite3
import contextlib
import io
import tempfile

from cco_analytics import cli as analytics_cli, store as analytics_store

from cco_filter import cli as filter_cli

from cco_index import cli as index_cli

from cco_agents import cli as agents_cli

from cco_routing import cli as routing_cli
from cco_quality import cli as quality_cli

VERSION = "0.7.0"
ROOT = Path(__file__).resolve().parent / "cco_assets"
START = "<!-- cco:start -->"
END = "<!-- cco:end -->"
START_BYTES = START.encode()
END_BYTES = END.encode()
RULES = "CLAUDE.md"
MANIFEST = ".cco/manifest.json"
JOURNAL = ".cco/pending.json"
PROJECT_RULES = """For substantial work, read .ai/PROJECT_STATE.md once when resuming.
Consult .ai/ARCHITECTURE.md, .ai/DECISIONS.md and .ai/TASKS.md only as relevant.
Verify stale claims and keep memory concise. Record actual test results and the
last verified commit when available. Avoid storing secrets or transcripts.
"""


def checked(root, relative):
    path = root
    for part in Path(relative).parts:
        path /= part
        if path.is_symlink():
            raise ValueError(f"Refusing symbolic link: {path}")
        attrs = getattr(path.lstat(), "st_file_attributes", 0) if path.exists() else 0
        if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
            raise ValueError(f"Refusing reparse point: {path}")
    return path


def read(path):
    if path.exists():
        if not path.is_file():
            raise ValueError(f"Expected a regular file: {path}")
        return path.read_bytes()
    return None


def atomic(path, content):
    if content is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            shutil.copymode(path, name)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def managed(old, body=None, separator=None):
    original = old or b""
    if original.count(START_BYTES) != original.count(END_BYTES) or original.count(START_BYTES) > 1:
        raise ValueError("Invalid CCO markers in CLAUDE.md")
    block = START_BYTES + b"\n" + body.strip() + b"\n" + END_BYTES if body is not None else b""
    if START_BYTES in original:
        first = original.index(START_BYTES)
        last = original.index(END_BYTES)
        if last < first:
            raise ValueError("Invalid CCO marker order")
        tail = last + len(END_BYTES)
        if body is None and separator is not None and original[tail:tail + 1] == b"\n":
            tail += 1
            if separator and original[:first].endswith(b"\n\n"):
                first -= 2
        result = original[:first] + block + original[tail:]
        return result
    if body is None:
        return old
    return original + (b"\n\n" if original else b"") + block + b"\n"


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def skills():
    return {
        f"skills/{src.parent.name}/SKILL.md": src.read_bytes()
        for src in sorted((ROOT / "skills").glob("*/SKILL.md"))
    }


def capture(root, names):
    return {name: read(checked(root, name)) for name in names}


def snapshot(values):
    return {
        name: None if value is None else {
            "data": base64.b64encode(value).decode("ascii"),
            "sha256": digest(value),
        }
        for name, value in values.items()
    }


def decode(values):
    result = {}
    for name, item in values.items():
        if item is None:
            result[name] = None
            continue
        data = base64.b64decode(item["data"], validate=True)
        if digest(data) != item["sha256"]:
            raise ValueError(f"Invalid snapshot checksum: {name}")
        result[name] = data
    return result


@contextmanager
def lock(root, filename):
    path = checked(root, filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def recover(root, journal_name, allowed):
    journal = checked(root, journal_name)
    payload = read(journal)
    if payload is None:
        return
    record = json.loads(payload)
    before = decode(record["before"])
    after = decode(record["after"])
    if before.keys() != after.keys() or not before.keys() <= set(allowed):
        raise ValueError("Unexpected paths in rollback journal")
    current = capture(root, before)
    for name, value in current.items():
        if value not in (before[name], after[name]):
            raise ValueError(f"Rollback conflicts with a newer edit: {name}")
    for name, value in before.items():
        if current[name] != value:
            atomic(checked(root, name), value)
    journal.unlink()


def apply(root, before, after, journal_name, dry_run=False):
    changes = {name: value for name, value in after.items() if before[name] != value}
    for name, value in changes.items():
        action = "Remove" if value is None else "Write"
        print(f"{'Would ' + action.lower() if dry_run else action}: {root / name}")
    if not changes or dry_run:
        return
    current = capture(root, changes)
    if any(current[name] != before[name] for name in changes):
        raise ValueError("A file changed during preflight. Retry the command.")
    journal = checked(root, journal_name)
    atomic(journal, json_bytes({"before": snapshot(current), "after": snapshot(changes)}))
    try:
        for name, value in changes.items():
            atomic(checked(root, name), value)
        journal.unlink()
    except BaseException:
        recover(root, journal_name, changes)
        raise


def manifest(raw, available):
    if raw is None:
        return {"skills": {}, "rules": None}
    record = json.loads(raw)
    if record.get("schema") != 1 or not isinstance(record.get("skills"), dict):
        raise ValueError("Invalid installation manifest")
    rules = record.get("rules")
    if "rules" not in record or (rules is not None and (
        not isinstance(rules, dict)
        or type(rules.get("created")) is not bool
        or type(rules.get("separator")) is not bool
    )):
        raise ValueError("Invalid managed-rules metadata")
    if not record["skills"].keys() <= available.keys():
        raise ValueError("This CCO version does not recognize installed skill paths")
    return record


def save_backup(home, values, label):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = checked(home, f".cco/backups/{stamp}-{label}.json")
    atomic(path, json_bytes({"schema": 1, "files": snapshot(values)}))
    print(f"Backup: {path}")


def global_change(home, command, dry_run=False, source=None):
    home = home.resolve()
    available = skills()
    names = [RULES, *available, MANIFEST]
    if dry_run:
        if read(checked(home, JOURNAL)) is not None:
            raise ValueError("Pending recovery. Run a mutating CCO command to recover.")
        return global_plan(home, command, dry_run, source, available, names)
    with lock(home, ".cco/lock"):
        recover(home, JOURNAL, [*names, "settings.json"])
        return global_plan(home, command, dry_run, source, available, names)


def global_plan(home, command, dry_run, source, available, names):
    before = capture(home, names)
    after = dict(before)
    record = manifest(before[MANIFEST], available)
    if command == "backup":
        if dry_run:
            print("Would create a local backup")
        else:
            save_backup(home, {**before, **capture(home, ["settings.json"])}, command)
        return
    if command == "restore":
        raw = json.loads(source.read_bytes())
        if raw.get("schema") != 1 or set(raw["files"]) != set(names) | {"settings.json"}:
            raise ValueError("Unsupported backup format or file list")
        restored = decode(raw["files"])
        target = manifest(restored[MANIFEST], available)
        for name in available:
            old = before[name]
            desired = restored[name]
            if old is not None and old != desired:
                if record["skills"].get(name) != digest(old):
                    raise ValueError(f"Restore would overwrite an external or modified skill: {name}")
        old = before[RULES]
        saved_rules = restored[RULES]
        current_rule = record["rules"]
        rule_body = None
        if saved_rules is not None:
            managed(saved_rules)  # Validate ordering and marker count.
        if saved_rules is not None and START_BYTES in saved_rules:
            rule_body = saved_rules[saved_rules.index(START_BYTES) + len(START_BYTES):saved_rules.index(END_BYTES)]
        if old is not None:
            separator = current_rule["separator"] if current_rule is not None else None
            restored[RULES] = managed(old, rule_body, separator)
            if current_rule is not None and current_rule["created"] and restored[RULES] == b"":
                restored[RULES] = None
        if target["rules"] is not None:
            if current_rule is not None:
                target["rules"] = current_rule
            elif old is not None:
                target["rules"] = {"created": False, "separator": bool(old and START_BYTES not in old)}
            restored[MANIFEST] = json_bytes(target)
        saved_settings = restored.pop("settings.json")
        # Settings are unchanged by install/update. Explicit restore adds only
        # missing keys, keeping current values, arrays and nested settings intact.
        settings = read(checked(home, "settings.json"))
        before["settings.json"] = settings
        after.update(restored)
        after["settings.json"] = settings
        if saved_settings is not None:
            saved = settings_object(saved_settings)
            current = settings_object(settings) if settings is not None else {}
            merged = merge_missing(current, saved)
            if settings is None or merged != current:
                after["settings.json"] = json_bytes(merged)
    elif command == "uninstall":
        rule = record["rules"]
        if rule is not None:
            old = before[RULES]
            updated = managed(old, separator=rule["separator"])
            if updated != old:
                after[RULES] = None if not updated and rule["created"] else updated
        for name, checksum in record["skills"].items():
            old = before[name]
            if old is not None and digest(old) == checksum:
                after[name] = None
            elif old is not None:
                print(f"Preserved modified skill: {home / name}")
        after[MANIFEST] = None
    else:
        old = before[RULES]
        if record["rules"] is None:
            record["rules"] = {"created": old is None, "separator": bool(old and START_BYTES not in old)}
        after[RULES] = managed(old, (ROOT / "templates/global.md").read_bytes())
        for name, content in available.items():
            installed = before[name]
            owned = record["skills"].get(name)
            if installed is not None and installed != content:
                if owned != digest(installed):
                    raise ValueError(f"Existing or modified skill differs: {home / name}")
            if installed is None or owned is not None:
                after[name] = content
                record["skills"][name] = digest(content)
        after[MANIFEST] = json_bytes({**record, "schema": 1, "version": VERSION})

    if not dry_run and after != before:
        settings = before.get("settings.json")
        if "settings.json" not in before:
            settings = read(checked(home, "settings.json"))
        save_backup(home, {**before, "settings.json": settings}, command)
    apply(home, before, after, JOURNAL, dry_run)
    if command == "uninstall" and not dry_run:
        for name in record["skills"]:
            path = checked(home, name).parent
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()


def settings_object(data):
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("Claude settings must contain a JSON object")
    return value


def merge_missing(current, saved):
    merged = dict(saved)
    for name, value in current.items():
        if isinstance(value, dict) and isinstance(saved.get(name), dict):
            value = merge_missing(value, saved[name])
        merged[name] = value
    return merged


def install(home):
    global_change(home, "install")


def uninstall(home):
    global_change(home, "uninstall")


def init(project, dry_run=False):
    project = project.resolve()
    if not project.is_dir():
        raise ValueError("Project directory must exist")
    templates = {
        f".ai/{path.name}": path.read_bytes()
        for path in sorted((ROOT / "templates/project").glob("*.md"))
    }
    templates[".ai/config.json"] = json_bytes({"schema": 1, "telemetry": False})
    journal = ".ai/.cco-pending.json"
    names = [RULES, *templates]

    def initialize():
        before = capture(project, names)
        after = {name: before[name] if before[name] is not None else content
                 for name, content in templates.items()}
        after[RULES] = managed(before[RULES], PROJECT_RULES.encode())
        apply(project, before, after, journal, dry_run)

    if dry_run:
        if read(checked(project, journal)) is not None:
            raise ValueError("Pending project recovery. Run cco init without --dry-run.")
        initialize()
    else:
        with lock(project, ".ai/.cco-lock"):
            recover(project, journal, names)
            initialize()


def report(home):
    home = home.resolve()
    available = skills()
    files = capture(home, [RULES, *available, MANIFEST, JOURNAL, "settings.json"])
    record = manifest(files[MANIFEST], available)
    global_rules = (ROOT / "templates/global.md").read_bytes()
    rules = files[RULES]
    rules_ok = rules is not None and managed(rules, global_rules) == rules
    print(f"CCO {VERSION}\nConfig: {home}\nManaged instructions: {'OK' if rules_ok else 'missing or modified'}")
    healthy = rules_ok and files[MANIFEST] is not None
    for name, content in available.items():
        actual = files[name]
        checksum = record["skills"].get(name)
        state = "missing"
        if actual is not None:
            state = "modified" if actual != content else "OK" if checksum else "external"
        print(f"{Path(name).parent.name}: {state}")
        healthy &= state in ("OK", "external") and (not checksum or digest(actual) == checksum)
    if files[JOURNAL] is not None:
        print("Pending recovery")
        healthy = False
    if files["settings.json"] is not None:
        settings_object(files["settings.json"])
    return healthy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--config-dir", type=Path, default=Path(
        os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"))
    parser.add_argument("--database", type=Path, help="Override the private analytics database path")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("install", "uninstall", "update", "backup", "restore", "init"):
        action = sub.add_parser(command)
        action.add_argument("--dry-run", action="store_true")
        if command == "restore":
            action.add_argument("backup", type=Path)
        if command == "init":
            action.add_argument("project", nargs="?", type=Path, default=Path.cwd())
    resume = sub.add_parser("resume")
    resume.add_argument("project", nargs="?", type=Path, default=Path.cwd())
    doctor = sub.add_parser("doctor")
    doctor.add_argument("--json", action="store_true")
    sub.add_parser("status")
    sub.add_parser("version")
    analytics_cli.add_commands(sub)
    filter_cli.add_commands(sub)
    index_cli.add_commands(sub)
    agents_cli.add_commands(sub)
    routing_cli.add_commands(sub)
    quality_cli.add_commands(sub)
    args = parser.parse_args()
    try:
        if args.command == "version":
            print(VERSION)
        elif args.command in ("install", "uninstall", "update", "backup", "restore"):
            global_change(args.config_dir, args.command, args.dry_run, getattr(args, "backup", None))
        elif args.command == "init":
            init(args.project, args.dry_run)
        elif args.command == "resume":
            state = read(checked(args.project.resolve(), ".ai/PROJECT_STATE.md"))
            if state is None:
                raise ValueError("Project memory missing. Run cco init.")
            print(state.decode("utf-8"), end="")
        elif args.command == "quality":
            import sys
            raise SystemExit(quality_cli.run(args,sys.modules[__name__]))
        elif args.command == "routing":
            import sys
            raise SystemExit(routing_cli.run(args,sys.modules[__name__]))
        elif args.command == "agents":
            import sys
            raise SystemExit(agents_cli.run(args,sys.modules[__name__]))
        elif args.command in index_cli.COMMANDS:
            raise SystemExit(index_cli.run(args))
        elif args.command in filter_cli.COMMANDS:
            raise SystemExit(filter_cli.run(args,VERSION,atomic,lock,checked))
        elif args.command in analytics_cli.COMMANDS:
            raise SystemExit(analytics_cli.run(args))
        elif args.command == "doctor":
            path = args.database or analytics_store.database_path(args.config_dir)
            details = io.StringIO()
            with contextlib.redirect_stdout(details):
                healthy = report(args.config_dir)
            analytics_health = "not initialized"
            if path.exists() or path.is_symlink():
                with analytics_store.connect(path) as database:
                    analytics_health = "OK" if analytics_store.integrity(database) else "failed"
            if args.json:
                analytics_cli.print_output({"installation_healthy":healthy,
                    "analytics":analytics_health,"claude_cli_available":bool(shutil.which("claude"))}, True)
            else:
                print(details.getvalue(),end="")
                print("Claude CLI:", shutil.which("claude") or "not on PATH")
                print("Analytics:",analytics_health)
            if not healthy or analytics_health == "failed":
                raise SystemExit(1)
        else:
            report(args.config_dir)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, SyntaxError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
