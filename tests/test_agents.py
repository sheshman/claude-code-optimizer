"""Agent activation ownership, recovery and measured usage."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import optimizer
from cco_agents import manage, reporting
from cco_agents.profiles import PROFILES, render
from cco_analytics import collector, store

CLI = Path(__file__).resolve().parents[1]/"optimizer.py"


class AgentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.home = self.root/"config"

    def call(self,*args,code=0):
        result = subprocess.run([sys.executable,str(CLI),"--config-dir",str(self.home),"agents",*args],
                                cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,code,result.stderr)
        return json.loads(result.stdout) if result.stdout else None

    def test_profiles_are_opt_in_review_only_and_inherit_model(self):
        catalog = self.call("list","--json")
        self.assertEqual(len(catalog["catalog"]),8)
        self.assertTrue(all(item["state"]=="inactive" for item in catalog["agents"]))
        self.assertFalse(self.home.exists())
        for role in PROFILES:
            header = render(role).split(b"---")[1]
            self.assertIn(b"model: inherit",header)
            self.assertIn(b"tools: Read, Grep, Glob",header)
            for capability in (b"Bash",b"Agent",b"Task",b"Write",b"Edit",b"MCP"):
                self.assertNotIn(capability,header)

    def test_scoped_selection_existing_settings_and_modified_file(self):
        self.home.mkdir()
        settings = self.home/"settings.json"
        settings.write_bytes(b'{"model":"opus"}\r\n')
        self.call("enable","--role","test","--dry-run","--json")
        self.assertFalse((self.home/"agents").exists())
        self.call("enable","--role","test","--json")
        self.call("enable","--role","test","--json")
        path = self.home/manage.PATHS["test"]
        self.assertEqual(path.read_bytes(),render("test"))
        project = self.root/"project"
        project.mkdir()
        self.call("enable","--project",str(project),"--role","database","--json")
        self.assertTrue((project/".claude"/manage.PATHS["database"]).is_file())
        response = self.call("status","--project",str(project),"--json")
        self.assertEqual(sum(x["state"]=="enabled" for x in response["inherited_global"]),1)
        self.assertEqual(sum(x["state"]=="enabled" for x in response["agents"]),1)
        path.write_bytes(b"user edited")
        self.call("doctor","--json",code=1)
        self.call("disable","--json")
        self.assertEqual(path.read_bytes(),b"user edited")
        self.assertEqual(settings.read_bytes(),b'{"model":"opus"}\r\n')
        self.call("disable","--project",str(project),"--json")
        self.assertFalse((project/".claude"/manage.PATHS["database"]).exists())

    def test_external_identical_and_conflicting_agent_are_preserved(self):
        path = self.home/manage.PATHS["code-review"]
        path.parent.mkdir(parents=True)
        path.write_bytes(render("code-review"))
        self.call("enable","--role","code-review","--json")
        self.call("disable","--role","code-review","--json")
        self.assertTrue(path.exists())
        path.write_bytes(b"custom")
        self.call("enable","--json",code=1)
        self.assertFalse((self.home/manage.PATHS["architecture"]).exists())
        self.assertEqual(path.read_bytes(),b"custom")

    def test_duplicate_name_under_different_file_is_refused(self):
        path = self.home/"agents"/"existing.md"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"---\nname: cco-debug\n---\nLocal content")
        self.call("enable","--role","debug","--json",code=1)
        self.assertFalse((self.home/manage.PATHS["debug"]).exists())

    def test_config_link_is_refused(self):
        project=self.root/"project"
        project.mkdir()
        self.home.mkdir()
        try:
            (project/".claude").symlink_to(self.home,target_is_directory=True)
        except OSError:
            self.skipTest("Symlink creation unavailable")
        self.call("enable","--project",str(project),"--json",code=1)
        self.assertFalse((self.home/"agents").exists())

    def test_partial_write_rolls_back(self):
        atomic = optimizer.atomic
        def fail(path,content):
            if path.name=="cco-test.md":
                raise OSError("simulated write error")
            atomic(path,content)
        with patch.object(optimizer,"atomic",side_effect=fail), self.assertRaises(OSError):
            manage.change(optimizer,self.home,"enable",["architecture","test"],False)
        self.assertFalse((self.home/manage.PATHS["architecture"]).exists())
        self.assertFalse((self.home/manage.JOURNAL).exists())

    def test_metadata_and_nested_cost_use_phase_two(self):
        project=self.root/"projects"/"fixture"
        child=project/"main"/"subagents"
        child.mkdir(parents=True)
        def record(role,request,count):
            return {"type":"assistant","sessionId":role,"uuid":request+"-event",
                    "requestId":request,"cwd":"/test/fixture","timestamp":"2026-01-05T00:00:00Z",
                    "message":{"id":request+"-message","model":"claude-test","usage":{"input_tokens":count},
                               "content":[{"type":"tool_use","id":request+"-tool","name":"Read",
                                           "input":{"file_path":"not-stored.py"}}]}}
        (project/"main.jsonl").write_text(json.dumps(record("main","req-a",8))+"\n",encoding="utf-8")
        (child/"agent-a.jsonl").write_text(json.dumps(record("native","req-b",3))+"\n",encoding="utf-8")
        with store.connect(store.database_path(self.home)) as db:
            collector.collect(db,self.root/"projects")
            rows = {row["scope"]:row["input_tokens"] for row in reporting.totals(db,session="main")}
            self.assertEqual(rows,{"main":8,"subagent":3})
        self.assertEqual(self.call("audit","--session","main","--json")["subjects_read_across_session_boundaries"],1)
        self.assertEqual(len(self.call("--session","main","--json")),1)
