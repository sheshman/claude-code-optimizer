"""Offline navigation comparisons using the existing Phase 2 benchmark table."""
import json
from pathlib import Path
import re
import secrets
import tempfile
import time

from cco_analytics import benchmark as comparisons, store as analytics
from cco_analytics.collector import identifier
from . import query, store, sources


def fixture(root):
    data = {
        "app.py": """from services import UserService

class Controller:
    def create(self, request):
        return UserService().create_user(request)

@router.get('/health')
def health():
    return {'ok': True}

def locate_user():
    return health()
""",
        "services.py": """class UserService:
    def create_user(self, payload):
        return normalize(payload)

def normalize(payload):
    return payload
""",
        "routes/web.php": "<?php\nRoute::get('/users', [UserController::class, 'index']);\n",
        "app/UserController.php": "<?php\nclass UserController {\n    public function index() {\n        return UserService::build();\n    }\n}\n",
        "app/UserService.php": "<?php\nclass UserService {\n    public static function build() {\n        return [];\n    }\n}\n",
    }
    for index in range(100):
        data[f"parallel/mod{index}.py"] = f"def function_{index:03}():\n    return {index}\n"
    for name,content in data.items():
        path = root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(content,encoding="utf-8")


CASES = (
    ("function","locate_user","app.py",None,r"^def locate_user\(",("app.py",)),
    ("class","UserService","services.py",None,r"^class UserService:",("services.py",)),
    ("method-references","create_user",None,"refs",r"\.create_user\(",("app.py",)),
    ("laravel-service","UserService","app","text",r"\bUserService\b",("app/UserController.php","app/UserService.php")),
    ("endpoint","health","app.py",None,r"^def health\(",("app.py",)),
    ("wide-symbol","function_097",None,None,r"^def function_097\(",("parallel/mod97.py",)),
    ("moved-symbol","locate_user","app.py",None,r"^def locate_user\(",("app.py",)),
)


def pair(db,root,case):
    name,term,scope,kind,pattern,expected = case
    path = root/scope if scope else root
    files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file() and sources.language(p.name))
    rope = re.compile(pattern)
    first = time.perf_counter_ns()
    baseline = []
    for file in files:
        rel = file.relative_to(root).as_posix()
        lines = query.source_lines(file.read_bytes(),sources.language(rel))
        for index,line in enumerate(lines,1):
            if rope.search(line):
                baseline.append({"path":rel,"line":index})
    elapsed = time.perf_counter_ns()-first
    start = time.perf_counter_ns()
    if kind=="text":
        indexed = query.text_references(db,root,term,scope,limit=100)["matches"]
    else:
        indexed = query.candidates(db,root,"refs" if kind=="refs" else "symbols",
                                   term,exact=True,kind="call" if kind=="refs" else None,path=scope,limit=100)["matches"]
    duration = time.perf_counter_ns()-start
    expected = set(expected)
    reports = []
    for route,items,time_ns in (("baseline",baseline,elapsed),("optimized",indexed,duration)):
        paths = {item["path"] for item in items}
        output = json.dumps([{"path":item["path"],"line":item.get("line",item.get("start"))}
                             for item in items],ensure_ascii=True)
        # Simulate an already-targeted definition read in both workflows.
        # The baseline receives the same three-line range, never a forced full file.
        lines_returned = bytes_returned = 0
        for item in items:
            number = item.get("line",item.get("start"))
            raw,_ = sources.read(root,item["path"])
            lines = query.source_lines(raw,sources.language(item["path"]))
            text = "".join(lines[number-1:number+2])
            lines_returned += len(lines[number-1:number+2])
            bytes_returned += len(text.encode())
        reports.append({"mode":route,"correct_files":len(paths&expected),"false_files":len(paths-expected),
                        "missing_files":len(expected-paths),"search_ns":time_ns,
                        "result_metadata_bytes":len(output.encode()),"returned_lines":lines_returned,
                        "returned_bytes":bytes_returned,"tool_calls_simulated":1+len(items)})
    return {"task":name,"baseline":reports[0],"optimized":reports[1]}


def run(args):
    prefix = args.record
    if prefix and (not identifier(prefix) or len(prefix)>70):
        raise ValueError("Use a short benchmark recording prefix")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()/"project"
        root.mkdir()
        fixture(root)
        with store.connect(Path(folder).resolve()/"index.sqlite3",root,create=True) as db:
            t0 = time.perf_counter_ns()
            store.update(db,root)
            build = time.perf_counter_ns()-t0
            reports = []
            for case in CASES:
                if case[0]=="moved-symbol":
                    file = root/"app.py"
                    file.write_text("# inserted line\n"+file.read_text(encoding="utf-8"),encoding="utf-8")
                    store.update(db,root)
                reports.append(pair(db,root,case))
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        size = (Path(folder).resolve()/"index.sqlite3").stat().st_size
    if prefix:
        with analytics.connect(args.database or analytics.database_path(args.config_dir)) as db:
            session = secrets.token_hex(8)
            for report in reports:
                name = f"{prefix}-{report['task']}"
                with analytics.transaction(db):
                    ids = []
                    for mode in ("baseline","optimized"):
                        cursor = db.execute("""INSERT INTO benchmark_runs
                            (name,mode,session,conditions,configuration,metrics,synthetic) VALUES(?,?,?,?,?,?,1)""",
                            (name,mode,f"index-{session}-{mode}",json.dumps({"fixture":"offline-navigation-v1"}),
                             json.dumps({"mode":mode}),json.dumps(report[mode])))
                        ids.append(cursor.lastrowid)
                report["comparison"] = comparisons.compare(db,name,*ids)
    return {"synthetic":True,"index_build_ns":build,"database_bytes":size,"matches":reports,
            "limitations":"The baseline is a targeted local text search, not a live Claude session. Tool counts are simulated."}
