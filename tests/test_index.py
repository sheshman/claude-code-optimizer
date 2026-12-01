"""Offline extraction, freshness, privacy and CLI regression tests."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from cco_analytics import store as analytics
from cco_index import benchmark, parsers, query, sources, store

CLI = Path(__file__).resolve().parents[1]/"optimizer.py"
SOURCE = """from pathlib import Path as LocalPath

class Base:
    def ready(self):
        return True

class Child(Base):
    @staticmethod
    def étude(value='literal-do-not-index'):
        return helper(value)

def helper(value):
    def nested():
        return value
    return nested()
"""


class IndexTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        self.root = root/"project"
        self.root.mkdir()
        self.db = root/"index.sqlite3"
        self.home = root/"claude"
        self.file = self.root/"source.py"
        self.file.write_text(SOURCE,encoding="utf-8")

    def lookup(self,db,term,**options):
        return query.candidates(db,self.root,"symbols",term,exact=True,**options)

    def cli(self,*args,code=0):
        result = subprocess.run([sys.executable,str(CLI),"--config-dir",str(self.home),*args,
                                 "--project",str(self.root),"--index-db",str(self.db),"--json"],
                                cwd=self.root,capture_output=True,text=True,encoding="utf-8",timeout=30)
        self.assertEqual(result.returncode,code,result.stderr)
        return json.loads(result.stdout) if result.stdout else None

    def test_python_ast_nested_unicode_and_metadata_minimization(self):
        with store.connect(self.db,self.root,True) as db:
            self.assertEqual(store.update(db,self.root)["parsed"],1)
            item = self.lookup(db,"Child.étude")["matches"][0]
            self.assertEqual((item["kind"],item["parent"],item["start"],item["end"]),("method","Child",8,10))
            self.assertEqual(item["signature"],"def étude(value)")
            self.assertEqual(self.lookup(db,"helper.nested")["matches"][0]["quality"],"ast")
            self.assertTrue(query.candidates(db,self.root,"symbols","ÉTU")["matches"])
            imports = query.candidates(db,self.root,"imports")["matches"]
            self.assertEqual((imports[0]["module"],imports[0]["alias"]),("pathlib","LocalPath"))
            self.assertEqual(query.candidates(db,self.root,"relations","Base")["matches"][0]["child"],"Child")
        self.assertNotIn(b"literal-do-not-index",self.db.read_bytes())

    def test_syntax_error_and_second_language_quality(self):
        self.file.write_text("def broken(\n",encoding="utf-8")
        (self.root/"controller.php").write_text("<?php\nclass Controller {\n public function run() {}\n}\n",encoding="utf-8")
        (self.root/"schema.sql").write_text("CREATE TABLE accounts (id INTEGER);",encoding="utf-8")
        with store.connect(self.db,self.root,True) as db:
            self.assertEqual(store.update(db,self.root)["parser_failures"],1)
            candidate = self.lookup(db,"run")["matches"][0]
            self.assertEqual(candidate["quality"],"candidate")
            self.assertIsNone(candidate["end"])
            self.assertTrue(self.lookup(db,"accounts")["matches"])
            text = query.text_references(db,self.root,"broken")
            self.assertEqual(text["matches"][0]["quality"],"text-candidate")

    def test_incremental_staleness_move_and_delete(self):
        other = self.root/"unchanged.py"
        other.write_text("def independent(): pass\n",encoding="utf-8")
        with store.connect(self.db,self.root,True) as db:
            self.assertEqual(store.update(db,self.root)["parsed"],2)
            self.assertEqual(store.update(db,self.root)["reused"],2)
            self.file.write_text("\n"+SOURCE,encoding="utf-8")
            self.assertEqual(self.lookup(db,"helper")["stale"],["source.py"])
            self.assertEqual(store.update(db,self.root)["parsed"],1)
            self.assertEqual(self.lookup(db,"helper")["matches"][0]["start"],13)
            self.file.rename(self.root/"moved.py")
            update = store.update(db,self.root)
            self.assertEqual((update["parsed"],update["removed"]),(1,1))
            self.assertEqual(self.lookup(db,"helper")["matches"][0]["path"],"moved.py")
            (self.root/"moved.py").unlink()
            self.assertEqual(store.update(db,self.root)["removed"],1)
            self.assertFalse(self.lookup(db,"helper")["matches"])

    def test_dependency_override_exclusions_and_symlinks(self):
        vendor = self.root/"vendor"
        vendor.mkdir()
        (vendor/"lib.py").write_text("def dependency(): pass\n",encoding="utf-8")
        (vendor/".env.py").write_text("def secret(): pass\n",encoding="utf-8")
        (self.root/"dump.sql").write_text("CREATE TABLE private_data(i INTEGER);",encoding="utf-8")
        outside = self.root.parent/"outside.py"
        outside.write_text("def private(): pass\n",encoding="utf-8")
        try:
            (self.root/"linked.py").symlink_to(outside)
        except OSError:
            pass  # Explicit traversal is still checked on this runner.
        with store.connect(self.db,self.root,True) as db:
            self.assertEqual(store.update(db,self.root)["files"],1)
            self.assertEqual(store.update(db,self.root,include=["vendor/*"])["files"],2)
            self.assertTrue(self.lookup(db,"dependency")["matches"])
            self.assertEqual(store.update(db,self.root,include=["vendor/*"],exclude=["vendor/*"])["files"],1)
        for name in ("../outside.py","linked.py","vendor/.env.py","/etc/passwd","vendor/../source.py","dump.sql"):
            with self.subTest(name=name),self.assertRaises((ValueError,OSError)):
                sources.read(self.root,name)

    @unittest.skipUnless(shutil.which("git"),"Git executable is unavailable")
    def test_git_checkouts_gitignore_and_untracked_paths(self):
        def git(*args):
            subprocess.run(["git","-C",str(self.root),*args],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        git("init","-b","main")
        git("config","user.name","Index Test")
        git("config","user.email","index-test@example.invalid")
        git("config","commit.gpgsign","false")
        (self.root/".gitignore").write_text("ignored.py\n",encoding="utf-8")
        git("add",".")
        git("commit","-m","base")
        git("switch","-c","feature")
        self.file.write_text("def branch_symbol(): pass\n",encoding="utf-8")
        git("commit","-am","feature")
        (self.root/"ignored.py").write_text("def ignored(): pass\n",encoding="utf-8")
        (self.root/"untracked.py").write_text("def untracked(): pass\n",encoding="utf-8")
        with store.connect(self.db,self.root,True) as db:
            self.assertEqual(store.update(db,self.root)["files"],2)
            self.assertTrue(self.lookup(db,"untracked")["matches"])
            git("switch","main")
            with self.assertRaisesRegex(ValueError,"revision"):
                self.lookup(db,"branch_symbol")
            self.assertEqual(store.update(db,self.root)["parsed"],1)
            self.assertTrue(self.lookup(db,"helper")["matches"])

    def test_cli_boundaries_references_reader_and_metrics(self):
        self.assertFalse(self.cli("index","status")["initialized"])
        self.assertEqual(self.cli("index","build")["files"],1)
        refs = self.cli("code","references","helper","--kind","call")
        self.assertEqual(refs["matches"][0]["parent"],"Child.étude")
        self.assertIn("unresolved",refs["resolution"])
        item = self.cli("code","read","--symbol","Child.étude","--related")
        self.assertIn("@staticmethod",item["text"])
        self.assertLess(item["returned_bytes"],item["full_file_bytes"])
        self.assertEqual(self.cli("code","read","--file","source.py","--full")["text"],SOURCE)
        self.assertEqual(self.cli("code","read","--symbol","Child.étude","--full")["text"],SOURCE)
        self.file.write_text("\n"+SOURCE,encoding="utf-8")
        self.assertIn("stale",self.cli("code","read","--symbol","Child.étude",code=1))
        with analytics.connect(analytics.database_path(self.home)) as db:
            rows = [tuple(row) for row in db.execute("SELECT operation,metrics FROM index_runs")]
            self.assertTrue(any("stale_detected" in metrics for _,metrics in rows))
            self.assertNotIn("source.py",json.dumps(rows))
        self.assertTrue(self.cli("index","doctor")["healthy"])
        self.assertTrue(self.cli("index","remove")["removed"])
        self.assertEqual(self.file.read_text(encoding="utf-8"),"\n"+SOURCE)

    def test_ambiguous_source_read_reports_candidates(self):
        (self.root/"copy.py").write_text(SOURCE,encoding="utf-8")
        self.cli("index","build")
        output = self.cli("code","read","--symbol","helper",code=1)
        self.assertEqual(len(output["matches"]),2)
        result = self.cli("code","search","' OR 1=1 --")
        self.assertEqual(result["matches"],[])

    def test_readers_keep_consistent_view_during_concurrent_reindex(self):
        with store.connect(self.db,self.root,True) as writer:
            store.update(writer,self.root)
            with store.connect(self.db,self.root) as reader:
                reader.execute("BEGIN")
                self.assertEqual(store.summary(reader)["files"],1)
                (self.root/"new.py").write_text("def new(): pass\n",encoding="utf-8")
                if writer.execute("PRAGMA journal_mode").fetchone()[0]=="wal":
                    store.update(writer,self.root)
                    self.assertEqual(store.summary(reader)["files"],1)
                    self.assertEqual(store.summary(writer)["files"],2)
                else:
                    writer.execute("BEGIN IMMEDIATE")
                    self.assertEqual(store.summary(reader)["files"],1)
                    writer.rollback()
            store.update(writer,self.root)
            self.assertEqual(store.summary(writer)["files"],2)
            self.assertTrue(store.integrity(writer))

    def test_older_sqlite_switches_existing_cache_from_wal(self):
        import sqlite3
        from unittest.mock import patch

        with store.connect(self.db,self.root,True) as db:
            store.update(db,self.root)
            db.execute("PRAGMA journal_mode=WAL")
        with patch.object(sqlite3,"sqlite_version_info",(3,51,0)):
            with store.connect(self.db,self.root) as db:
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0],"delete")
                self.assertEqual(store.summary(db)["files"],1)
                self.assertTrue(store.integrity(db))

    def test_phase_two_benchmark_database_receives_metadata(self):
        result = self.cli("index","benchmark","--record","fixture")
        self.assertEqual(len(result["matches"]),len(benchmark.CASES))
        self.assertTrue(all(row["comparison"]["comparable"] for row in result["matches"]))
        self.assertTrue(all(row["optimized"]["missing_files"]==0 for row in result["matches"]))
