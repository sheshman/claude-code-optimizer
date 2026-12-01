"""Transactional opt-in activation preserving user-owned descriptions."""
import json
import os
from pathlib import Path

from .profiles import PROFILES, render

MANIFEST = ".cco/agents-manifest.json"
JOURNAL = ".cco/agents-pending.json"
PATHS = {role:f"agents/cco-{role}.md" for role in PROFILES}


def owned(raw):
    if raw is None:
        return {}
    record = json.loads(raw)
    values = record.get("files") if isinstance(record,dict) and record.get("schema")==1 else None
    if (not isinstance(values,dict) or not values.keys()<=set(PATHS.values())
        or any(not isinstance(item,str) or len(item)!=64 for item in values.values())):
        raise ValueError("Invalid CCO agent ownership manifest")
    return values


def check_shadowing(api,root,roles):
    agents = api.checked(root,"agents")
    if not agents.is_dir():
        return
    wanted = {f"cco-{role}".encode():PATHS[role] for role in roles}
    for directory,dirs,names in os.walk(agents,followlinks=False):
        here = Path(directory)
        dirs[:] = [name for name in dirs if not (here/name).is_symlink()]
        for name in names:
            path = here/name
            if path.suffix.lower()!=".md" or path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            with api.checked(root,relative).open("rb") as stream:
                header = stream.read(16384).splitlines()
            if not header or header[0].strip()!=b"---":
                continue
            for line in header[1:]:
                if line.strip()==b"---":
                    break
                key,_,value = line.partition(b":")
                declared = value.split(b"#",1)[0].strip().strip(bytes((34,39)))
                if key==b"name" and declared in wanted and relative!=wanted[declared]:
                    raise ValueError("A user agent already declares the requested CCO name")


def change(api,root,operation,roles,dry_run):
    names = [*PATHS.values(),MANIFEST]

    def perform():
        if operation=="enable":
            check_shadowing(api,root,roles)
        before = api.capture(root,names)
        after = dict(before)
        files = owned(before[MANIFEST])
        for role in roles:
            name = PATHS[role]
            old = before[name]
            registered = files.get(name)
            if operation=="enable":
                data = render(role)
                if old is None or (registered is not None and api.digest(old)==registered):
                    after[name] = data
                    files[name] = api.digest(data)
                elif old!=data:
                    raise ValueError(f"Existing or modified agent is user-owned: {name}")
            elif registered is not None:
                if old is not None and api.digest(old)==registered:
                    after[name] = None
                files.pop(name)
        after[MANIFEST] = api.json_bytes({"schema":1,"files":files}) if files else None
        return before,after

    if dry_run:
        if api.read(api.checked(root,JOURNAL)) is not None:
            raise ValueError("Pending agent recovery. Run the command without --dry-run.")
        before,after = perform()
        return [name for name in names if before[name]!=after[name]]
    with api.lock(root,".cco/agents.lock"):
        api.recover(root,JOURNAL,names)
        before,after = perform()
        api.apply(root,before,after,JOURNAL)
    return [name for name in names if before[name]!=after[name]]


def status(api,root):
    files = api.capture(root,[*PATHS.values(),MANIFEST,JOURNAL])
    registry = owned(files[MANIFEST])
    agents = []
    for role,name in PATHS.items():
        value = files[name]
        fingerprint = registry.get(name)
        if value is None:
            state = "missing" if fingerprint else "inactive"
        elif fingerprint is None:
            state = "user-owned"
        elif api.digest(value)!=fingerprint:
            state = "modified"
        elif value!=render(role):
            state = "update available"
        else:
            state = "enabled"
        agents.append({"name":f"cco-{role}","state":state})
    return {"agents":agents,"recovery_pending":files[JOURNAL] is not None}
