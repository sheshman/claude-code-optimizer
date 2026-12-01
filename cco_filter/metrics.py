"""Local output measurements and synthetic scenarios for Phase 2 comparison."""

from datetime import datetime, timezone
import json
import secrets
import time

from cco_analytics import benchmark, store
from .engine import Result, filter_bytes, line_count

FIELDS = (
    "mode","category","reason","original_bytes","filtered_bytes","original_lines",
    "filtered_lines","duration_ns","exit_code","cco_version",
)


def append(db, row):
    columns = ",".join(("created",*FIELDS))
    marks = ",".join("?" for _ in range(len(FIELDS)+1))
    db.execute(f"INSERT INTO filter_runs({columns}) VALUES({marks})",
               (datetime.now(timezone.utc).isoformat(),*(row[name] for name in FIELDS)))


def stats(db):
    return [dict(row) for row in db.execute("""
        SELECT mode,category,reason,count(*) AS operations,count(original_bytes) AS measured,
        sum(original_bytes) AS original_bytes,sum(filtered_bytes) AS filtered_bytes,
        sum(original_bytes-filtered_bytes) AS reduced_bytes,
        sum(original_lines) AS original_lines,sum(filtered_lines) AS filtered_lines,
        sum(original_lines-filtered_lines) AS reduced_lines,
        sum(duration_ns) AS duration_ns,count(CASE WHEN exit_code<>0 THEN 1 END) AS nonzero_exits
        FROM filter_runs GROUP BY mode,category,reason ORDER BY mode,category,reason
    """)]


def scenarios():
    def tests(size):
        cases = (f"tests/test_example.py::test_case_{i:06} PASSED [100%]\n" for i in range(size))
        return ("".join(cases)+f"===== {size} passed in 0.50s =====\n").encode()

    npm = b"> app@1.0 build\n> vite build\n"+b"transforming...\n"*8000+"✓ built in 1.20s\n".encode()
    php = b"PHPUnit 11.0 by Sebastian Bergmann and contributors.\n"+b"...... 6 / 6 (100%)\n"*300+b"OK (6 tests, 6 assertions)\n"
    return {
        "pytest-1000":("pytest",tests(1000),b"",0),
        "pytest-10000":("pytest",tests(10000),b"",0),
        "log-100000":("log",b"INFO repeated completed worker step\n"*100000,b"",0),
        "npm-build":("npm",npm,b"",0),
        "phpunit":("phpunit",php,b"",0),
        "laravel":("artisan",php,b"",0),
        "failed-tests":("pytest",b"Traceback:\nAssertionError: expected value\n",b"full failure\n",9),
        "mixed-streams":("pytest",tests(200),b"warning: preserved in diagnostic stream\n",0),
        "multilingual":("pytest","Erreur inattendue\n許可がありません\n".encode(),b"",0),
        "security-warning":("npm",npm+b"AVISO DE SEGURIDAD: acceso inseguro\n",b"",0),
        "unrecognized":("pytest",b"unrecognizable\x00output\n",b"",0),
        "large-git-patch":("git-patch",b"diff --git a/file b/file\n"+b"- before\n+ after\n"*32000,b"",0),
    }


PRESERVE_WHOLE_OUTPUT = {
    "failed-tests","mixed-streams","multilingual","security-warning","unrecognized","large-git-patch",
}


def measure(out, err, family, mode, code, must_preserve=False):
    started = time.perf_counter_ns()
    outcome = (Result(out,"diagnostic-stream") if err and not code and mode!="off"
               else filter_bytes(out,family,mode,code))
    elapsed = time.perf_counter_ns()-started
    critical = must_preserve or code!=0 or family=="git-patch"
    return {
        "original_bytes":len(out)+len(err),
        "filtered_bytes":len(outcome.output)+len(err),
        "original_lines":line_count(out)+line_count(err),
        "filtered_lines":line_count(outcome.output)+line_count(err),
        "duration_ns":elapsed,
        "exit_code":code,
        "critical_preserved": not critical or outcome.output==out,
        "stderr_preserved": True,
        "reason":outcome.reason,
    }


def suite(db=None, version=None, prefix=None):
    runs = scenarios()
    reports = []
    suffix = secrets.token_hex(6)
    for name,(family,out,err,code) in runs.items():
        baseline = measure(out,err,family,"off",code)
        for mode in ("conservative","balanced"):
            result = measure(out,err,family,mode,code,name in PRESERVE_WHOLE_OUTPUT)
            comparison = {
                "scenario":name,"mode":mode,"baseline":baseline,"result":result,
                "reduced_bytes":baseline["filtered_bytes"]-result["filtered_bytes"],
                "reduced_lines":baseline["filtered_lines"]-result["filtered_lines"],
            }
            if db is not None:
                label = f"{prefix}-{name}-{mode}"
                conditions = json.dumps({"engine":"offline-output","fixture":name,"version":version},sort_keys=True)
                with store.transaction(db):
                    ids = []
                    for phase,config,measurement in (
                        ("baseline","off",baseline),("optimized",mode,result)
                    ):
                        row = db.execute("""INSERT INTO benchmark_runs
                            (name,mode,session,conditions,configuration,metrics,synthetic)
                            VALUES(?,?,?,?,?,?,1)""",(label,phase,f"fixture-{suffix}-{config}",conditions,
                                                      json.dumps({"profile":config}),json.dumps(measurement)))
                        ids.append(row.lastrowid)
                comparison["benchmark"] = label
                comparison["run_ids"] = ids
                comparison["comparison"] = benchmark.compare(db,label,*ids)
            reports.append(comparison)
    return reports
