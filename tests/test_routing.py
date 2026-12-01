"""Deterministic policy gates, scope precedence and privacy."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from cco_analytics import collector, store
from cco_routing import engine, state

CLI = Path(__file__).resolve().parents[1]/"optimizer.py"
SAFE_DOC = engine.Task("documentation","low","simple","file",True)
ECONOMY = {**state.DEFAULT,"enabled":True,"profile":"economy","model_approval":True}


class PolicyTests(unittest.TestCase):
    def test_quality_first_preserves_model_even_with_model_approval(self):
        result = engine.decide(SAFE_DOC,{**ECONOMY,"profile":"quality-first"},approval="haiku")
        self.assertEqual((result["model"],result["effort"]),("keep","keep"))
        self.assertIsNone(result["launch_argv"])
        self.assertIsNone(result["model_suggestion"])

    def test_model_handoff_requires_scope_and_exact_fresh_approval(self):
        for approval in (None,"sonnet"):
            result = engine.decide(SAFE_DOC,ECONOMY,approval=approval)
            self.assertEqual(result["model_suggestion"],"haiku")
            self.assertIsNone(result["launch_argv"])
        result = engine.decide(SAFE_DOC,{**ECONOMY,"model_approval":False},approval="haiku")
        self.assertIsNone(result["launch_argv"])
        result = engine.decide(SAFE_DOC,ECONOMY,approval="haiku")
        self.assertEqual(result["launch_argv"],["claude","--model","haiku"])
        self.assertEqual(result["model"],"keep")

    def test_wrong_model_proposals_blocked_even_by_custom_rule(self):
        for kind in engine.PROTECTED:
            with self.subTest(kind=kind):
                config = {**ECONOMY,"profile":"custom","rules":{kind:{"model":"haiku"}}}
                attempt = engine.decide(engine.Task(kind,"low","simple","file",True),config,approval="haiku")
                self.assertTrue(attempt["protected"])
                self.assertIsNone(attempt["model_suggestion"])
        for risk in ("unknown","normal","high","critical"):
            attempt = engine.decide(engine.Task("documentation",risk,"simple","file",True),ECONOMY,approval="haiku")
            self.assertIsNone(attempt["launch_argv"])
        for task in (engine.Task("documentation","low","simple","repository",True),
                     engine.Task("documentation","low","medium","file",True),
                     engine.Task("documentation","low","simple","file",False)):
            self.assertIsNone(engine.decide(task,ECONOMY,approval="haiku")["launch_argv"])

    def test_opusplan_is_explicit_and_planning_only(self):
        config = {**ECONOMY,"profile":"custom",
                  "rules":{"planning":{"model":"opusplan"},"documentation":{"model":"opusplan"}}}
        self.assertIsNone(engine.decide(SAFE_DOC,config,approval="opusplan")["launch_argv"])
        plan = engine.decide(engine.Task("planning","low","medium","module",True),config,approval="opusplan")
        self.assertEqual(plan["launch_argv"],["claude","--model","opusplan"])
        self.assertIn("Sonnet",next(item["message"] for item in plan["reasons"] if item["code"]=="opusplan"))

    def test_methods_use_availability_and_deterministic_evidence(self):
        config = {**state.DEFAULT,"enabled":True}
        test = engine.Task("test","normal","complex","repository",False,True,False,True)
        options = engine.Available(True,True,True,True)
        history = engine.History(10,90000,2)
        plan = engine.decide(test,config,options,history)
        self.assertEqual(plan,engine.decide(test,config,options,history))
        self.assertEqual(plan["methods"],["direct","persistent-memory","code-index","targeted-read","output-filter"])
        self.assertIsNone(plan["specialist"])
        self.assertIn("reuse-evidence",[r["code"] for r in plan["reasons"]])
        self.assertEqual(engine.decide(test,config,options)["specialist"],"cco-test")
        self.assertIsNone(engine.decide(engine.Task("documentation","low","simple","file",True,True),
                                        config,options)["specialist"])


class CLITests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.config = self.root/"config"
        self.project = self.root/"work"
        self.project.mkdir()

    def call(self,*args,code=0,routing=True,cwd=None):
        command = [sys.executable,str(CLI),"--config-dir",str(self.config)]
        command.extend(["routing",*args] if routing else args)
        result = subprocess.run(command,cwd=cwd or self.project,text=True,encoding="utf-8",
                                capture_output=True,timeout=30)
        self.assertEqual(result.returncode,code,result.stderr)
        return json.loads(result.stdout) if result.stdout else None

    def test_default_off_and_project_override(self):
        result = self.call("recommend","--json")
        self.assertFalse(result["enabled"])
        self.assertFalse(self.config.exists())
        self.call("enable","--scope","global","--json")
        self.call("config","--scope","global","--profile","adaptive","--model-approval","on","--json")
        self.call("disable","--json")
        self.assertFalse(self.call("status","--json")["enabled"])
        self.assertTrue(self.call("status","--project",str(self.root),"--json")["enabled"])
        self.assertFalse((self.config/"settings.json").exists())
        self.assertFalse((self.project/".claude").exists())

    def test_config_rejects_invalid_rule_without_mutation(self):
        self.call("config","--profile","custom","--json")
        route = list((self.config/".cco/routing/projects").glob("*.json"))[0]
        old = route.read_bytes()
        invalid = self.root/"rules.json"
        invalid.write_text('{"documentation":{"model":"sonnet; rogue"}}',encoding="utf-8")
        self.call("config","--rules",str(invalid),"--json",code=1)
        self.assertEqual(old,route.read_bytes())

    def test_explain_does_not_persist_and_recommend_records_metadata(self):
        self.call("enable","--json")
        self.call("config","--profile","adaptive","--model-approval","on","--json")
        task = ("--kind","documentation","--risk","low","--complexity","simple",
                "--scope","file","--read-only","--approve-model","sonnet","--json")
        first = self.call("explain",*task)
        self.assertEqual(self.call("stats","--json")["decisions"],0)
        self.assertEqual(first,self.call("recommend",*task))
        stats = self.call("stats","--json")
        self.assertEqual((stats["decisions"],stats["handoffs"]),(1,1))
        with store.connect(store.database_path(self.config)) as db:
            payload = json.dumps([tuple(row) for row in db.execute("SELECT * FROM routing_decisions")])
        self.assertNotIn(str(self.root),payload)
        self.assertNotIn("launch_argv",payload)

    def test_target_project_inventory_and_session_history(self):
        self.call("enable","--json")
        (self.project/"sample.py").write_text("def sample():\n    return 42\n",encoding="utf-8")
        self.call("index","build","--json",routing=False)
        self.call("filter","enable","--project","--archive","on","--archive-dir",
                  str(self.root/"archives"),"--json",routing=False)
        directory = self.root/"transcripts"/"sample"
        directory.mkdir(parents=True)
        row = {"type":"user","sessionId":"local-session","uuid":"event-id","message":{"content":[
            {"type":"tool_result","tool_use_id":"tool-id","content":"x"*70000}]}}
        (directory/"session.jsonl").write_text(json.dumps(row)+"\n",encoding="utf-8")
        with store.connect(store.database_path(self.config)) as db:
            collector.collect(db,directory.parent)
        payload = self.call("explain","--project",str(self.project),"--kind","test","--risk","low",
                            "--complexity","medium","--scope","module","--session","local-session","--json",
                            cwd=self.root)
        self.assertIn("code-index",payload["methods"])
        self.assertIn("output-filter",payload["methods"])
        self.assertEqual(payload["history"]["largest_output_bytes"],70000)

    def test_benchmark_records_safe_synthetic_policy_checks(self):
        result = self.call("benchmark","--record","optional-check","--json")
        self.assertTrue(result["synthetic"])
        self.assertTrue(all(item["comparison"]["comparable"] for item in result["comparisons"]))
        self.assertTrue(all(item["optimized"]["protected_model_preserved"] for item in result["comparisons"]))
