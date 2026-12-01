"""Offline accounting, checkpoint, privacy and CLI regression tests."""

from contextlib import closing
import csv
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from cco_analytics import benchmark, collector, reporting, store

CLI = Path(__file__).resolve().parents[1] / "optimizer.py"
STAMP = "2026-01-05T20:05:00Z"
USAGE = dict(zip(store.TOKEN_FIELDS,(10,3,20,40)))
SECRET = "local-synthetic-secret-example-never-store"


def assistant(request="req-1", message="msg-1", session="session-1", uuid="event-1",
              usage=USAGE, content=(), stamp=STAMP):
    return {"type":"assistant","sessionId":session,"uuid":uuid,"requestId":request,
            "timestamp":stamp,"cwd":"/test/project","message":{
                "id":message,"model":"claude-test","usage":usage,"content":list(content)}}


def encode(*rows):
    return b"".join(json.dumps(row).encode()+b"\n" for row in rows)


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.dbpath = self.root/"analytics.sqlite3"
        self.transcripts = self.root/"projects"
        self.source = self.transcripts/"project"/"session-1.jsonl"
        self.source.parent.mkdir(parents=True)

    def usage(self, **filters):
        with store.connect(self.dbpath) as db:
            return next(reporting.usage(db,**filters))

    def import_data(self, full=False):
        with store.connect(self.dbpath) as db:
            return collector.collect(db,self.transcripts,full)

    def test_fragmented_accounting_and_missing_values(self):
        partial = {**USAGE,"output_tokens":1}
        expected = {**USAGE,"output_tokens":7}
        first = assistant(usage=partial)
        final = assistant(request=None,uuid="event-2",usage=expected)
        missing = assistant(request="req-2",message="msg-2",uuid="event-3",
                            usage={"input_tokens":5,"cache_read_input_tokens":0,"output_tokens":True})
        self.source.write_bytes(encode(first,final,missing))
        (self.source.parent/"copy.jsonl").write_bytes(encode(first,final))
        self.import_data()
        totals = self.usage()
        self.assertEqual([totals[k] for k in store.TOKEN_FIELDS],[15,7,20,40])
        self.assertEqual(totals["requests"],2)
        self.assertEqual(totals["cache_read_input_tokens_samples"],2)
        self.assertEqual(totals["output_tokens_samples"],1)
        self.assertEqual(totals["average_input_tokens"],7.5)
        self.assertEqual(self.usage(group="week")["bucket"],"2026-01-05")
        self.assertEqual(self.import_data()["records"],0)
        self.import_data(full=True)
        self.assertEqual(self.usage(),totals)

    def test_forked_transcript_does_not_charge_replayed_request_twice(self):
        replay = assistant(session="fork",uuid="fork-event",stamp="2026-01-05T20:07:00Z")
        self.source.write_bytes(encode(assistant(),replay))
        self.import_data()
        self.assertEqual(self.usage()["requests"],1)
        self.assertEqual(self.usage(session="session-1")["output_tokens"],3)
        self.assertEqual(self.usage(session="fork")["requests"],0)

    def test_incremental_partial_repair_replacement_and_deleted_sources(self):
        first = encode(assistant())
        second = encode(assistant("req-2","msg-2",uuid="event-2"))
        self.source.write_bytes(first+b"not-json\n"+second[:35])
        result = self.import_data()
        self.assertEqual((result["records"],result["malformed"],result["partial"]),(2,1,1))
        self.assertEqual(self.import_data()["unchanged"],1)
        with self.source.open("ab") as stream:
            stream.write(second[35:])
        self.assertEqual(self.import_data()["records"],1)
        self.assertEqual(self.usage()["requests"],2)
        replacement = self.source.with_suffix(".new")
        replacement.write_bytes(encode(assistant("req-3","msg-3",uuid="event-3")))
        replacement.replace(self.source)
        self.import_data()
        self.assertEqual(self.usage()["requests"],1)
        self.source.unlink()
        self.assertEqual(self.import_data()["missing"],1)
        self.assertEqual(self.usage()["requests"],1)

    def test_subagents_results_privacy_and_context(self):
        read = {"type":"tool_use","name":"Read","id":"read-1","input":{"file_path":"/private/"+SECRET}}
        repeat = {**read,"id":"read-2"}
        result = {"type":"user","sessionId":"session-1","timestamp":STAMP,
                  "message":{"content":[{"type":"tool_result","tool_use_id":item["id"],
                                          "content":SECRET} for item in (read,repeat)]}}
        self.source.write_bytes(encode(assistant(content=(read,repeat)),result,
            {"type":"user","sessionId":"session-1","message":{"content":SECRET}}))
        sub = self.source.parent/"session-1"/"subagents"/"agent-x.jsonl"
        sub.parent.mkdir(parents=True)
        sub.write_bytes(encode(assistant("req-agent","msg-agent",session="different-agent-session")))
        other = self.transcripts/"other-project"
        other.mkdir()
        unrelated = assistant("req-other","msg-other",session="elsewhere")
        unrelated["cwd"] = "/other/project"
        (other/"new.jsonl").write_bytes(encode(unrelated))
        original = hashlib.sha256(self.source.read_bytes()).digest()
        self.import_data()
        self.assertEqual(original,hashlib.sha256(self.source.read_bytes()).digest())
        self.assertEqual(self.usage(session="session-1")["input_tokens"],20)
        self.assertEqual(self.usage(project="/other/project")["input_tokens"],10)
        with store.connect(self.dbpath) as db:
            self.assertEqual(list(reporting.sessions(db,agents=True))[0]["session"],"session-1/x")
            self.assertEqual(list(reporting.tools(db))[0]["result_text_bytes"],len(SECRET)*2)
            report = reporting.context(db,session="session-1")
            self.assertEqual(report["signals"]["repeated_reads"],1)
            self.assertEqual(report["signals"]["reads_with_identical_returned_text"],1)
        self.assertNotIn(SECRET.encode(),self.dbpath.read_bytes())

    def test_oversized_line_is_skipped_without_losing_next_record(self):
        from unittest.mock import patch
        self.source.write_bytes(b"a"*4096+b"\n"+encode(assistant()))
        with patch.object(collector,"MAX_LINE",1024):
            self.assertEqual(self.import_data()["malformed"],1)
        self.assertEqual(self.usage()["requests"],1)

    def test_missing_identifiers_and_bad_values_are_reported(self):
        self.source.write_bytes(encode(assistant(request=None,message=None),assistant("req-2","msg-2",
            usage={"input_tokens":-1,"output_tokens":0,"cache_read_input_tokens":"100"})))
        self.import_data()
        totals = self.usage()
        self.assertIsNone(totals["cache_read_input_tokens"])
        self.assertIsNone(totals["input_tokens"])
        self.assertEqual(totals["output_tokens"],0)
        with store.connect(self.dbpath) as db:
            self.assertEqual(reporting.coverage(db)["assistant_rows_without_request_or_message_id"],1)

    def test_database_initialization_integrity_and_backup(self):
        snapshot = self.root/"snapshot.sqlite3"
        restored = self.root/"restored.sqlite3"
        self.source.write_bytes(encode(assistant()))
        self.import_data()
        with store.connect(self.dbpath) as db:
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0],1)
            self.assertTrue(store.integrity(db))
            self.assertEqual(db.execute("SELECT max(version) FROM schema_migrations").fetchone()[0],store.VERSION)
        store.transfer(self.dbpath,snapshot)
        with self.assertRaises(FileExistsError):
            store.transfer(self.dbpath,snapshot)
        store.transfer(restored,snapshot,restore=True)
        with store.connect(restored) as db:
            self.assertEqual(next(reporting.usage(db))["output_tokens"],3)
        with closing(sqlite3.connect(restored)) as db:
            db.execute("PRAGMA user_version=999")
        with self.assertRaisesRegex(ValueError,"Unsupported"):
            with store.connect(restored):
                pass
        with self.assertRaises(ValueError):
            store.transfer(self.dbpath,restored,restore=True)
        self.assertEqual(self.usage()["output_tokens"],3)

    def cli(self, *args, code=0):
        run = subprocess.run([sys.executable,str(CLI),"--database",str(self.dbpath),*args],
                             text=True,capture_output=True)
        self.assertEqual(run.returncode,code,run.stderr)
        return run.stdout

    def test_concurrent_imports_serialize_checkpoints(self):
        self.source.write_bytes(encode(assistant()))
        self.import_data()
        with self.source.open("ab") as target:
            target.write(encode(assistant("request-2","message-2",uuid="entry-2")))
        command = [sys.executable,str(CLI),"--database",str(self.dbpath),
                   "collect","--source",str(self.transcripts),"--json"]
        workers = [subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                   for _ in range(2)]
        imported = 0
        try:
            for worker in workers:
                stdout,stderr = worker.communicate(timeout=20)
                self.assertEqual(worker.returncode,0,stderr)
                imported += json.loads(stdout)["records"]
        finally:
            for worker in workers:
                if worker.poll() is None:
                    worker.kill()
                    worker.communicate()
        self.assertEqual(imported,1)
        self.assertEqual(self.usage()["requests"],2)

    def test_linked_transcripts_and_unrelated_paths_are_skipped(self):
        self.source.write_bytes(encode(assistant()))
        outside = self.root/"private.jsonl"
        outside.write_bytes(encode(assistant("o","o",session="outside")))
        try:
            (self.source.parent/"link.jsonl").symlink_to(outside)
        except OSError as error:
            self.skipTest(f"Symlink creation unavailable: {error}")
        self.assertEqual(self.import_data()["files"],1)
        self.assertEqual(self.usage()["requests"],1)

    def test_cli_filters_and_anonymous_export(self):
        self.source.write_bytes(encode(assistant()))
        self.assertEqual(json.loads(self.cli("collect","--source",str(self.transcripts),"--json"))["files"],1)
        self.assertEqual(json.loads(self.cli("stats","--project","--json"))[0]["bucket"],"/test/project")
        self.assertEqual(json.loads(self.cli("audit","--session","session-1","--json"))["usage"]["requests"],1)
        self.assertIn("session-1",self.cli("export","--format","json"))
        for format in ("json","csv"):
            result = self.cli("export","--format",format,"--group-by","request","--anonymize")
            for key in ("/test/project","session-1","req-1"):
                self.assertNotIn(key,result)
            rows = json.loads(result) if format=="json" else list(csv.DictReader(io.StringIO(result)))
            self.assertEqual(int(rows[0]["output_tokens"]),3)
        self.cli("stats","--limit","-1",code=1)
        self.cli("benchmark",code=1)

    def test_benchmark_comparison_controlled_conditions_and_quality(self):
        self.source.write_bytes(encode(assistant("req-a","msg-a",session="baseline"),
            assistant("req-b","msg-b",session="optimized",usage={**USAGE,"output_tokens":2}),
            assistant("req-c","msg-c",session="different")))
        self.import_data()
        md={"task":SECRET,"model":"claude-test","claude_version":"2.1.327","commit":"a"*40,
            "initial_context":"clean","thinking":"default","cache":"warm","environment":"same",
            "cco_version":"0.2.0","cco_configuration":"off","synthetic":True,
            "tests_passed":1,"tests_total":1,"completed":True,"regression":False,
            "security_findings":0,"duration_seconds":7}
        with store.connect(self.dbpath) as db:
            benchmark.record(db,"fixture","baseline","baseline",md)
            benchmark.record(db,"fixture","optimized","optimized",{**md,"cco_configuration":"on"})
            result = benchmark.compare(db,"fixture")
            self.assertTrue(result["comparable"])
            self.assertTrue(result["synthetic"])
            self.assertEqual(result["deltas_optimized_minus_baseline"]["output_tokens"],-1)
            self.assertEqual(result["absolute_metrics"]["optimized"]["test_pass_rate"],1)
            third = benchmark.record(db,"fixture","optimized","different",{**md,"cache":"cold","cco_configuration":"on"})
            self.assertEqual(benchmark.compare(db,"fixture",optimized=third["run"])["mismatched_conditions"],["cache"])
            self.assertNotIn(SECRET,json.dumps(benchmark.report(db,"fixture")))
