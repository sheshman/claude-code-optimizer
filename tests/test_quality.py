import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import optimizer
from cco_analytics import benchmark, store
from cco_quality import cli, engine


class QualityTests(unittest.TestCase):
    def test_gate_prioritizes_failure_and_required_evidence(self):
        passed = engine.Result("syntax", "PASS", "source-valid")
        skipped = engine.Result("unit", "SKIPPED", "approval-required")
        failed = engine.Result("security", "FAIL", "vulnerabilities", severity="critical")
        self.assertEqual(engine.aggregate([passed, skipped], ["unit"]), "NOT VERIFIED")
        self.assertEqual(engine.aggregate([passed, skipped, failed], ["unit"]), "FAIL")
        self.assertEqual(engine.aggregate([passed, skipped], ["syntax"]), "WARNING")
        inapplicable = engine.Result("migration", "SKIPPED", "no-applicable-files")
        self.assertEqual(engine.aggregate([passed, inapplicable], ["syntax"]), "PASS")
        self.assertEqual(engine.aggregate([skipped], []), "SKIPPED")

    def test_no_execution_without_approval_and_no_migrate_adapter(self):
        with patch.object(engine, "inventory", return_value=["tests/test_app.py", "db/migrations/1.sql"]), \
             patch.object(engine, "run_tool") as runner:
            results = engine.run(Path.cwd(), engine.DEFAULT, selected=("unit", "security"))
        self.assertEqual(["SKIPPED", "SKIPPED"], [result.status for result in results])
        runner.assert_not_called()
        self.assertNotIn("migration", engine.GUARDED)

    def test_python_parser_never_imports_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            path = root / "source.py"
            path.write_text("raise RuntimeError('would execute if imported')\n", encoding="utf-8")
            good = engine.check_files(root, [path.name], "syntax", 2)
            path.write_text("def invalid definition\n", encoding="utf-8")
            bad = engine.check_files(root, [path.name], "syntax", 2)
            migration = root / "migrations"
            migration.mkdir()
            (migration / "001.py").write_text("raise RuntimeError('never run')\n", encoding="utf-8")
            result = engine.check_files(root, ["migrations/001.py"], "migration", 2)
        self.assertEqual(good.status, "PASS")
        self.assertEqual(bad.status, "FAIL")
        self.assertEqual(result.status, "NOT VERIFIED")
        self.assertEqual(result.checked, 1)

    def test_configuration_invalid_and_no_applicable_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / "package.json").write_text('{"value": NaN}', encoding="utf-8")
            self.assertEqual(engine.check_files(root, ["package.json"], "configuration", 2).status, "FAIL")
            self.assertEqual(engine.check_files(root, [], "configuration", 2).status, "SKIPPED")

    def test_native_discovery_excludes_project_path_entries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            with patch.object(engine.os, "get_exec_path", return_value=["", ".", str(root / "bin")]), \
                 patch.object(engine.shutil, "which") as lookup:
                self.assertIsNone(engine.find_tool("git", root))
                lookup.assert_not_called()

    def test_windows_native_lookup_passes_an_explicit_exe_suffix(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp).resolve()
            git = str(directory / "system" / "git.exe")
            with patch.object(engine.sys, "platform", "win32"), \
                 patch.object(engine.os, "get_exec_path", return_value=[str(directory / "system")]), \
                 patch.object(engine.shutil, "which", return_value=git) as lookup:
                self.assertEqual(engine.find_tool("git", directory / "repo"), git)
                lookup.assert_called_once_with(git)

    def test_discovery_is_static(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / "package.json").write_text(json.dumps({"scripts": {
                "test:unit": "node --test", "test:integration": "probe-db", "lint": "lint"
            }}), encoding="utf-8")
            discovered = engine.discover(root, ["package.json", "package-lock.json", "tsconfig.json"])
        self.assertEqual(discovered["integration"], ("npm", "run", "test:integration"))
        self.assertEqual(discovered["static"], ("npm", "run", "lint"))
        self.assertEqual(discovered["dependencies"][0], "npm")

    def test_empty_and_skipped_tests_cannot_pass(self):
        command = (sys.executable, "-m", "unittest")
        for text, expected in (
            (b"Ran 0 tests in 0.000s\n\nOK\n", "NOT VERIFIED"),
            (b"Ran 1 test in 0.000s\r\n\r\nOK (skipped=1)\r\n", "NOT VERIFIED"),
            (b"Ran 2 tests in 0.000s\n\nOK (skipped=1)\n", "WARNING"),
            (b"Ran 1 test in 0.000s\n\nOK\n", "PASS"),
        ):
            with self.subTest(expected=expected, text=text), patch.object(engine, "capture", return_value=(0, text)):
                self.assertEqual(engine.run_tool(Path.cwd(), "unit", command, 1).status, expected)
        with patch.object(engine, "capture", return_value=(1, b"")):
            self.assertEqual(engine.run_tool(Path.cwd(), "unit", command, 1).status, "FAIL")

    def test_audit_errors_are_distinguished_from_findings(self):
        command = ("npm", "audit", "--json")
        with patch.object(engine, "capture", return_value=(1, b'{"error":{"code":"E401"}}')):
            self.assertEqual(engine.run_tool(Path.cwd(), "dependencies", command, 1).status, "NOT VERIFIED")
        evidence = b'{"metadata":{"vulnerabilities":{"total":2,"critical":1,"high":0,"medium":0,"moderate":0,"low":1}}}'
        with patch.object(engine, "capture", return_value=(1, evidence)):
            result = engine.run_tool(Path.cwd(), "dependencies", command, 1)
        self.assertEqual((result.status, result.findings, result.severity), ("FAIL", 2, "critical"))

    def test_diff_checks_staged_and_unstaged_results(self):
        with patch.object(engine, "capture", side_effect=[(0, b""), (2, b"")]) as call:
            self.assertEqual(engine.diff(Path.cwd(), 1).status, "FAIL")
        self.assertIn("--cached", call.call_args.args[1])
        with patch.object(engine, "capture", side_effect=[(0, b""), (128, b"")]):
            self.assertEqual(engine.diff(Path.cwd(), 1).status, "NOT VERIFIED")

    def test_quality_regression_and_safe_fallback(self):
        previous = [engine.Result("unit", "PASS", "test-runner-completed").output()]
        status = engine.regression([engine.Result("unit", "SKIPPED", "approval-required")], previous)
        self.assertEqual(status.status, "NOT VERIFIED")
        status = engine.regression([engine.Result("unit", "FAIL", "tool-reported-failure")], previous)
        self.assertEqual(status.status, "FAIL")
        self.assertEqual(engine.fallback([status], "filtering")["attribution"], "unverified")

    def test_comparison_cannot_trade_quality_for_tokens(self):
        clean = {"completed": True, "changes_correct": True, "regression_count": 0,
                 "test_pass_rate": 1.0, "tests_total": 4, "security_findings": 0}
        optimized = dict(clean)
        comparison = {"comparable": True, "absolute_metrics": {"baseline": clean, "optimized": optimized}}
        self.assertEqual(benchmark.assess_quality(comparison), "PASS")
        optimized["test_pass_rate"] = 0.75
        self.assertEqual(benchmark.assess_quality(comparison), "FAIL")
        optimized.update(clean)
        del optimized["changes_correct"]
        self.assertEqual(benchmark.assess_quality(comparison), "NOT VERIFIED")
        comparison["comparable"] = False
        self.assertEqual(benchmark.assess_quality(comparison), "NOT COMPARABLE")
        self.assertFalse(benchmark.historical_quality()["comparable"])

    def test_quality_comparison_records_only_sanitized_outcome(self):
        with tempfile.TemporaryDirectory() as temp, store.connect(Path(temp) / "metrics.db") as db:
            condition = {"test_conditions": "digest", "source_tree": "digest"}
            metrics = {"completed": True, "changes_correct": True, "regression_count": 0,
                       "security_findings": 0, "tests_total": 4, "test_pass_rate": 1.0, "requests": 0}
            for mode in ("baseline", "optimized"):
                db.execute("""INSERT INTO benchmark_runs(name,mode,session,conditions,configuration,metrics,synthetic)
                            VALUES(?,?,?,?,?,?,?)""", ("fixture", mode, mode, json.dumps(condition),
                                                       json.dumps({"config": mode}), json.dumps(metrics), 1))
            result = benchmark.compare_quality(db, "fixture")
            self.assertEqual(result["quality_status"], "PASS")
            self.assertIsNone(result["absolute_metrics"]["baseline"]["total_tokens"])
            self.assertEqual(db.execute("SELECT outcome FROM quality_comparisons").fetchone()[0], "NOT VERIFIED")
            db.execute("UPDATE benchmark_runs SET conditions='{}' WHERE mode='optimized'")
            result = benchmark.compare_quality(db, "fixture")
            self.assertFalse(result["comparable"])

    @unittest.skipUnless(shutil.which("git"), "Git is required for project discovery")
    def test_cli_policy_scope_numeric_reporting_and_no_hooks(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            root = base / "project"
            root.mkdir()
            other = base / "other"
            other.mkdir()
            home = base / "home"
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            source = root / "source.py"
            source.write_text("broken ! syntax\n", encoding="utf-8")
            policy = base / "policy.json"
            policy.write_text('{"mandatory":true,"required":["unit"]}', encoding="utf-8")

            def invoke(*args, project=root):
                output = io.StringIO()
                argv = ["cco", "--config-dir", str(home), "quality", *args, "--project", str(project), "--json"]
                with patch.object(sys, "argv", argv), contextlib.redirect_stdout(output):
                    with self.assertRaises(SystemExit) as result:
                        optimizer.main()
                return result.exception.code, json.loads(output.getvalue())

            code, output = invoke("gate")
            self.assertEqual((code, output["status"]), (0, "FAIL"))
            code, _ = invoke("config", "--policy", str(policy))
            self.assertEqual(code, 0)
            code, output = invoke("gate", "--affected-feature", "routing")
            self.assertEqual((code, output["status"]), (1, "FAIL"))
            self.assertEqual(output["fallback"]["feature"], "routing")
            code, reports = invoke("report")
            self.assertEqual(len(reports), 2)
            self.assertNotIn("broken", json.dumps(reports))
            self.assertEqual(invoke("report", project=other)[1], [])
            self.assertEqual(list((root / ".git" / "hooks").glob("*")), [
                path for path in (root / ".git" / "hooks").glob("*") if path.name.endswith(".sample")])
            with store.connect(store.database_path(home)) as db:
                self.assertEqual(cli.reports(db, "another-project"), [])


if __name__ == "__main__":
    unittest.main()
