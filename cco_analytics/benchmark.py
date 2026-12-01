"""Compare recorded sessions without executing a task or calling an API."""

import json
import math
import re

from .collector import SECRET_PATTERN, fingerprint, identifier, number
from .reporting import usage
from .store import TOKEN_FIELDS, transaction

MATCHED = ("task","model","claude_version","commit","initial_context","thinking","cache","environment")
CONFIG = ("cco_version","cco_configuration")
QUALITY = ("tests_passed","tests_total","completed","regression","security_findings")


def record(db, name, mode, session, metadata):
    if not identifier(name):
        raise ValueError("Benchmark name must be a short identifier")
    if not isinstance(metadata,dict) or set(metadata)-set((*MATCHED,*CONFIG,*QUALITY,"synthetic","duration_seconds")):
        raise ValueError("Unknown benchmark metadata fields")
    if not all(field in metadata for field in (*MATCHED,*CONFIG)) or type(metadata.get("synthetic")) is not bool:
        raise ValueError("Benchmark requires controlled conditions, CCO configuration and a synthetic flag")
    if not isinstance(metadata["commit"],str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}",metadata["commit"]):
        raise ValueError("Benchmark commit must contain a full hexadecimal Git hash")
    for field in ("model","claude_version","cco_version"):
        if (not isinstance(metadata[field],str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,150}",metadata[field])
            or SECRET_PATTERN.search(metadata[field])):
            raise ValueError(f"Invalid benchmark {field}")
    if any(metadata[field] is None or metadata[field] == "" for field in (*MATCHED,*CONFIG)):
        raise ValueError("Benchmark conditions must be explicitly set")
    with transaction(db):
        source = db.execute("SELECT * FROM sessions WHERE session=?",(session,)).fetchone()
        if source is None:
            raise ValueError("Import the benchmark session before recording it")
        evidence = [row[0] for row in db.execute(
            """SELECT DISTINCT q.model FROM requests q JOIN sessions s USING(session)
            WHERE (s.session=? OR s.parent=?) AND q.model IS NOT NULL""",(session,session))]
        if metadata["model"] not in evidence:
            raise ValueError("Declared model does not appear in the benchmark session")
        key = bytes.fromhex(db.execute("SELECT value FROM metadata WHERE key='fingerprint_key'").fetchone()[0])
        conditions = {field:metadata[field] if field in ("model","claude_version","commit")
                      else fingerprint(key,metadata[field]) for field in MATCHED}
        conditions["observed_models"] = sorted(evidence)
        configuration = {"cco_version":metadata["cco_version"],
                         "cco_configuration":fingerprint(key,metadata["cco_configuration"])}
        aggregate = next(usage(db,session=session))
        metrics = {field:aggregate[field] for field in (*TOKEN_FIELDS,"requests")}
        metrics["coverage"] = {field:aggregate[field+"_samples"] for field in TOKEN_FIELDS}
        metrics["session_duration_seconds"] = source["duration_seconds"]
        for field in QUALITY:
            value = metadata.get(field)
            if value is not None and (type(value) is not bool if field in ("completed","regression") else number(value) is None):
                raise ValueError(f"Invalid benchmark metric {field}")
            metrics[field] = value
        passed,total = metrics["tests_passed"],metrics["tests_total"]
        if passed is not None and total is not None and passed > total:
            raise ValueError("Tests passed cannot exceed total tests")
        metrics["test_pass_rate"] = passed/total if passed is not None and total else None
        duration = metadata.get("duration_seconds")
        if duration is not None and (type(duration) not in (float,int) or not 0 <= duration <= 10**12 or not math.isfinite(duration)):
            raise ValueError("Declared task duration must be a finite nonnegative number of seconds")
        metrics["task_duration_seconds"] = duration
        counts = db.execute("""SELECT count(*) AS tool_calls,
            count(CASE WHEN o.tool='Read' THEN 1 END) AS file_reads FROM observations o
            JOIN sessions s USING(session) WHERE (s.session=? OR s.parent=?) AND o.kind='tool_call'""",
            (session,session)).fetchone()
        metrics.update(dict(counts))
        row = db.execute("""INSERT INTO benchmark_runs(name,mode,session,conditions,configuration,metrics,synthetic)
            VALUES(?,?,?,?,?,?,?)""",(name,mode,session,json.dumps(conditions,sort_keys=True),
                                    json.dumps(configuration,sort_keys=True),json.dumps(metrics),int(metadata["synthetic"])))
        return {"run":row.lastrowid,"mode":mode,"metrics":metrics,"synthetic":metadata["synthetic"]}


def report(db, name):
    rows = []
    for row in db.execute("SELECT * FROM benchmark_runs WHERE name=? ORDER BY id",(name,)):
        item = dict(row)
        for field in ("conditions","configuration","metrics"):
            item[field] = json.loads(item[field])
        rows.append(item)
    return rows


def compare(db, name, baseline=None, optimized=None):
    runs = report(db,name)
    a = [row for row in runs if row["mode"]=="baseline" and (baseline is None or row["id"]==baseline)]
    b = [row for row in runs if row["mode"]=="optimized" and (optimized is None or row["id"]==optimized)]
    if len(a)!=1 or len(b)!=1:
        raise ValueError("Choose exactly one baseline and optimized run using their IDs")
    first, second = a[0],b[0]
    mismatch = [name for name,value in first["conditions"].items() if second["conditions"].get(name)!=value]
    if first["synthetic"]!=second["synthetic"]:
        mismatch.append("synthetic")
    if first["session"]==second["session"]:
        mismatch.append("same_session")
    if first["configuration"]==second["configuration"]:
        mismatch.append("identical_cco_configuration")
    if mismatch:
        return {"comparable":False,"mismatched_conditions":mismatch,"baseline":first["id"],"optimized":second["id"]}
    delta = {}
    for field,value in first["metrics"].items():
        other = second["metrics"].get(field)
        if type(value) not in (int,float) or type(other) not in (int,float):
            continue
        if field in TOKEN_FIELDS and (
            first["metrics"]["coverage"][field]!=first["metrics"]["requests"]
            or second["metrics"]["coverage"][field]!=second["metrics"]["requests"]
        ):
            continue
        delta[field] = other-value
    return {"comparable":True,"synthetic":bool(first["synthetic"]),"baseline":first["id"],
            "optimized":second["id"],"deltas_optimized_minus_baseline":delta,
            "absolute_metrics":{"baseline":first["metrics"],"optimized":second["metrics"]}}
