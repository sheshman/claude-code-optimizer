"""Metadata-only decisions and offline policy comparison."""
import json
import secrets
from collections import Counter
from contextlib import closing

from cco_analytics import benchmark, store

from .engine import Available, History, Task, decide
from .state import DEFAULT, connection


def record(db,task,result,elapsed):
    db.execute("""INSERT INTO routing_decisions(profile,kind,risk,complexity,scope,decision,elapsed_ns)
        VALUES(?,?,?,?,?,?,?)""",
        (result["profile"],task.kind,task.risk,task.complexity,task.scope,json.dumps({
            "methods":result["methods"],"suggested_alias":result["model_suggestion"],
            "manual_handoff":result["launch_argv"] is not None,
            "reasons":[item["code"] for item in result["reasons"]],
        }),elapsed))


def stats(path):
    if not path.exists():
        return {"decisions":0,"profiles":{},"methods":{},"model_suggestions":{}}
    with closing(connection(path)) as db:
        if db.execute("PRAGMA application_id").fetchone()[0]!=store.APPLICATION_ID:
            raise ValueError("Selected database is not a CCO analytics database")
        db.execute("PRAGMA trusted_schema=OFF")
        profile_counts,methods,models = Counter(),Counter(),Counter()
        decisions = elapsed = handoffs = 0
        if db.execute("PRAGMA user_version").fetchone()[0]>=4:
            for profile,item,duration in db.execute("SELECT profile,decision,elapsed_ns FROM routing_decisions"):
                details = json.loads(item)
                decisions += 1
                elapsed += duration
                handoffs += int(details["manual_handoff"])
                profile_counts[profile] += 1
                methods.update(details["methods"])
                if details["suggested_alias"]:
                    models.update([details["suggested_alias"]])
    return {"decisions":decisions,"profiles":dict(profile_counts),"methods":dict(methods),
            "model_suggestions":dict(models),"handoffs":handoffs,"total_decision_ns":elapsed}


CASES = {
    "small-doc":(Task("documentation","low","simple","file",True,True),Available(specialist=True),History(),False),
    "protected-review":(Task("review","high","complex","repository",True,True),Available(index=True,specialist=True),History(),True),
    "known-test-output":(Task("test","low","medium","module"),Available(filter=True),History(8,70000),False),
    "review-with-prior-agent":(Task("architecture","normal","complex","module",False,True),Available(specialist=True),History(subagent_calls=1),True),
    "unknown":(Task(),Available(),History(),True),
}


def suite(db=None,prefix=None):
    reports = []
    signature = secrets.token_hex(8)
    for name,(task,features,history,protected) in CASES.items():
        pair = {}
        ids = []
        for mode,profile in (("baseline","quality-first"),("optimized","adaptive")):
            outcome = decide(task,{**DEFAULT,"enabled":True,"profile":profile,"model_approval":True},
                             features,history,approval="sonnet")
            pair[mode] = {
                "protected_model_preserved": int(not protected or outcome["launch_argv"] is None),
                "specialist_recommended":int(outcome["specialist"] is not None),
                "method_count":len(outcome["methods"]),
                "manual_handoff":int(outcome["launch_argv"] is not None),
            }
            if db is not None:
                row = db.execute("""INSERT INTO benchmark_runs
                    (name,mode,session,conditions,configuration,metrics,synthetic) VALUES(?,?,?,?,?,?,1)""",
                    (f"{prefix}-{name}",mode,f"routing-{signature}-{mode}",
                     json.dumps({"fixture":"routing-v1","task":name}),json.dumps({"profile":profile}),
                     json.dumps(pair[mode])))
                ids.append(row.lastrowid)
        result = {"fixture":name,**pair}
        if db is not None:
            result["comparison"] = benchmark.compare(db,f"{prefix}-{name}",*ids)
        reports.append(result)
    return {"synthetic":True,"comparisons":reports,
            "note":"Offline policy checks. No model calls, outcome quality scores, or token-savings estimates."}
