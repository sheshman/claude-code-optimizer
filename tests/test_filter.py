"""Offline, cross-platform regression tests for output safety and integration."""

from contextlib import closing
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from cco_analytics import benchmark, store
from cco_filter import engine, metrics

CLI = Path(__file__).resolve().parents[1]/"optimizer.py"
SUCCESS = b"tests/test_demo.py::test_one PASSED [100%]\n"*12+b"===== 12 passed in 0.10s =====\n"
DIAGNOSTIC = "AVISO: verificación de seguridad\n権限がありません\n".encode()


class RecognizerTests(unittest.TestCase):
    def test_golden_test_output(self):
        golden = b"===== 12 passed in 0.10s =====\n[CCO: 12 successful progress lines omitted]\n"
        self.assertEqual(engine.filter_bytes(SUCCESS,"pytest","balanced").output,golden)
        self.assertEqual(engine.filter_bytes(SUCCESS,"pytest","off").output,SUCCESS)
        self.assertEqual(engine.filter_bytes(SUCCESS,"pytest","balanced").output,golden)

    def test_diagnostics_and_machine_data_are_lossless(self):
        for raw in (SUCCESS+DIAGNOSTIC, SUCCESS+b"Traceback:\n  stack frame\n",
                    b'{"test":"output"}\n',b"<results/>\n",b"foo,bar\n1,2\n",
                    b"SELECT 1;\n",b"\x00\xff",b"\x1b]52;unsupported\x07",
                    b"===== 12 passed in 0.1s =====\nAssertionError\n"):
            with self.subTest(raw=raw[-25:]):
                self.assertEqual(engine.filter_bytes(raw,"pytest","aggressive").output,raw)
        self.assertEqual(engine.filter_bytes(SUCCESS,"pytest","balanced",42).output,SUCCESS)
        self.assertEqual(engine.filter_bytes(SUCCESS,"git-patch","balanced").output,SUCCESS)

    def test_ansi_and_crlf_are_cleaned_only_with_recognized_success(self):
        raw = b"\x1b[32m"+SUCCESS.replace(b"\n",b"\r\n")+b"\x1b[0m"
        result = engine.filter_bytes(raw,"pytest","balanced")
        self.assertEqual(result.reason,"filtered")
        self.assertNotIn(b"\x1b",result.output)
        unknown = b"\x1b[31m"+DIAGNOSTIC+b"\x1b[0m"
        self.assertEqual(engine.filter_bytes(unknown,"pytest","balanced").output,unknown)

    def test_command_profiles_and_raw_policies(self):
        for argv,family in [
            (["pytest"],"pytest"),(["python3","-m","unittest"],"unittest"),
            (["composer"],"composer"),(["php","artisan","test"],"artisan"),
            (["git","diff","--stat"],"git-stat"),(["git","diff","--stat","--patch"],"git-patch"),
            (["docker","compose","ps"],"docker-compose"),(["kubectl","get"],"kubectl"),
            (["ssh","host"],"ssh"),(["tsc"],"typescript"),
        ]:
            self.assertEqual(engine.category(argv),family)
        for argv in (["pytest","--json-report"],["pytest","--junitxml=file"],["pytest","|"],
                     ["pip","install","--no-input","https://user:secret@example.com/x"],
                     ["pip","install","project"],["docker","ps"],["git","push"]):
            self.assertFalse(engine.eligible(argv,engine.category(argv)))

    def test_benchmark_offline_through_phase_two_tables(self):
        with tempfile.TemporaryDirectory() as folder:
            with store.connect(Path(folder)/"usage.sqlite3") as db:
                comparisons = metrics.suite(db,"0.3.0","fixture")
                self.assertEqual(len(comparisons),24)
                self.assertTrue(all(item["result"]["critical_preserved"] for item in comparisons))
                self.assertTrue(all(item["result"]["stderr_preserved"] for item in comparisons))
                pair = benchmark.compare(db,"fixture-pytest-10000-balanced")
                self.assertTrue(pair["comparable"])
                self.assertTrue(pair["synthetic"])
                self.assertLess(pair["deltas_optimized_minus_baseline"]["filtered_bytes"],0)
                self.assertEqual(pair["deltas_optimized_minus_baseline"]["exit_code"],0)

    def test_phase_two_database_and_backup_migrate_without_data_loss(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            snapshot = root/"old.sqlite3"
            destination = root/"restored.sqlite3"
            with closing(sqlite3.connect(snapshot,isolation_level=None)) as db:
                for statement in store.SCHEMA:
                    db.execute(statement)
                db.execute("INSERT INTO metadata VALUES ('fingerprint_key',?)",("12"*32,))
                db.execute("INSERT INTO schema_migrations VALUES (1)")
                db.execute(f"PRAGMA application_id={store.APPLICATION_ID}")
                db.execute("PRAGMA user_version=1")
                db.execute("INSERT INTO import_sources(root,path,identity) VALUES ('root','path','identity')")
            store.transfer(destination,snapshot,restore=True)
            with store.connect(destination) as db:
                self.assertEqual([row[0] for row in db.execute("SELECT version FROM schema_migrations ORDER BY version")],list(range(1,store.VERSION+1)))
                self.assertTrue(store.integrity(db))
                self.assertEqual(db.execute("SELECT count(*) FROM import_sources").fetchone()[0],1)
                self.assertEqual(metrics.stats(db),[])


class WrapperTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.home = self.root/"claude"
        self.project = self.root/"project"
        self.archive = self.root/"archives"
        self.project.mkdir()
        (self.project/"pytest.py").write_text(
            "import pathlib, sys\n"
            "p = pathlib.Path('executions')\n"
            "with p.open('ab') as f: f.write(b'1')\n"
            f"report = {SUCCESS!r}\n"
            "if 'huge' in sys.argv: report = b'X' * (8*1024*1024+800) + b'\\n'\n"
            "if 'quota' in sys.argv: report = report + b'...' * 500000 + b'\\n'\n"
            "sys.stdout.buffer.write(report)\n"
            f"if 'warn' in sys.argv: sys.stderr.buffer.write({DIAGNOSTIC!r})\n"
            "if 'fail' in sys.argv: sys.stderr.buffer.write(b'Traceback: full details\\n'); sys.exit(37)\n",
            encoding="utf-8",
        )

    def cli(self,*args,code=0,cwd=None):
        invocation = [sys.executable,str(CLI),"--config-dir",str(self.home),*args]
        result = subprocess.run(invocation,cwd=cwd or self.project,stdin=subprocess.DEVNULL,
                                capture_output=True,timeout=25)
        self.assertEqual(result.returncode,code,result.stderr)
        return result

    def enable(self, *args):
        self.cli("filter","enable","--mode","balanced","--archive","on",
                 "--archive-dir",str(self.archive),*args)

    def run_fixture(self,*args,code=0):
        return self.cli("run","--text","--",sys.executable,"-m","pytest",*args,code=code)

    def test_default_off_and_requires_archive(self):
        self.assertEqual(self.run_fixture().stdout,SUCCESS)
        self.assertFalse(self.home.exists())
        self.cli("filter","enable")
        self.assertEqual(self.run_fixture().stdout,SUCCESS)
        self.assertFalse(self.archive.exists())

    def test_single_execution_archive_and_local_analytics(self):
        self.enable()
        result = self.run_fixture()
        expected = engine.filter_bytes(SUCCESS,"pytest","balanced").output
        if result.stdout!=expected:
            self.fail(f"Expected filtered output, got {self.cli('filter','stats','--json').stdout!r}")
        self.assertEqual(result.stderr,b"")
        self.assertEqual((self.project/"executions").read_bytes(),b"1")
        raw = self.cli("run","--",sys.executable,"-m","pytest")
        self.assertEqual(raw.stdout,SUCCESS)
        entries = json.loads(self.cli("filter","logs","--json").stdout)
        self.assertEqual(len(entries),1)
        self.assertEqual(self.cli("filter","logs",entries[0]["id"]).stdout,SUCCESS)
        self.assertEqual(self.cli("filter","logs",entries[0]["id"],"--stream","stderr").stdout,b"")
        rows = json.loads(self.cli("filter","stats","--json").stdout)
        self.assertEqual(next(row for row in rows if row["reason"]=="filtered")["reduced_bytes"],len(SUCCESS)-len(result.stdout))
        with store.connect(store.database_path(self.home)) as db:
            row = dict(db.execute("SELECT * FROM filter_runs WHERE reason='filtered'").fetchone())
            self.assertEqual(row["exit_code"],0)
            self.assertNotIn(str(self.project),json.dumps(row))
            self.assertNotIn("test_one",json.dumps(row))
        self.assertEqual(json.loads(self.cli("filter","clean","--all","--json").stdout)["removed"],1)
        self.assertEqual(self.cli("filter","logs","--json").stdout.strip(),b"[]")

    def test_error_and_warning_streams_original_with_no_archive(self):
        self.enable()
        fail = self.run_fixture("fail",code=37)
        self.assertEqual((fail.stdout,fail.stderr),(SUCCESS,b"Traceback: full details\n"))
        warning = self.run_fixture("warn")
        self.assertEqual((warning.stdout,warning.stderr),(SUCCESS,DIAGNOSTIC))
        self.assertFalse(self.archive.exists())

    def test_archive_quota_and_retention_are_fail_open(self):
        self.enable("--quota-mib","1","--retention-days","1")
        self.assertEqual(self.run_fixture("quota").stdout,SUCCESS+b"..."*500000+b"\n")
        self.run_fixture()
        item = next(self.archive.glob("*.zip"))
        os.utime(item,(10,10))
        self.assertEqual(self.cli("filter","logs","--json").stdout.strip(),b"[]")
        self.assertFalse(item.exists())

    def test_bounded_overflow_leaves_stream_unchanged(self):
        self.enable()
        result = self.run_fixture("huge")
        self.assertEqual(result.stdout,b"X"*(8*1024*1024+800)+b"\n")
        self.assertFalse(self.archive.exists())

    def test_native_argv_retains_quotes_and_never_expands_shell(self):
        text = "with spaces \"quotes\" ; $(echo no) & %PATH% | > payload"
        result = self.cli("run","--",sys.executable,"-c","import sys; print(sys.argv[1])",text)
        self.assertEqual(result.stdout.strip().decode(),text)
        self.assertFalse((self.project/"payload").exists())
        self.cli("run","--","cco-nonexistent-executable-fixture",code=127)

    def test_timeout_and_child_signal(self):
        result = self.cli("run","--timeout","0.8","--",sys.executable,"-u","-c",
                          "import time; print('before sleep',flush=True); time.sleep(10)",code=124)
        self.assertIn(b"before sleep",result.stdout)
        if os.name!="nt":
            self.cli("run","--",sys.executable,"-c","import signal;signal.raise_signal(signal.SIGTERM)",
                     code=-signal.SIGTERM)

    def test_project_override_and_aggressive_confirmation(self):
        self.enable()
        self.cli("filter","disable","--project")
        self.assertEqual(self.run_fixture().stdout,SUCCESS)
        self.assertEqual(json.loads(self.cli("filter","status","--project","--json").stdout)["mode"],"off")
        self.assertEqual(json.loads(self.cli("filter","status","--json").stdout)["mode"],"balanced")
        self.cli("filter","enable","--mode","aggressive",code=1)
        self.cli("filter","enable","--mode","aggressive","--allow-aggressive")

    def test_git_worktree_archive_is_rejected(self):
        (self.project/".git").mkdir()
        self.cli("filter","enable","--archive","on","--archive-dir",str(self.project/"outputs"),code=1)
        self.assertFalse((self.project/"outputs").exists())
