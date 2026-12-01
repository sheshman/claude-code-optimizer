"""Offline reproduction for index build, incremental and query timings."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cco_index import query, store


def measure(size):
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        root = base/"fixture"
        root.mkdir()
        path = base/"index.sqlite3"
        for index in range(size):
            group = root/f"g{index//1000:03}"
            group.mkdir(exist_ok=True)
            (group/f"m{index:06}.py").write_text(f"def symbol_{index:06}():\n    return abs({index})\n",encoding="utf-8")
        target = root/f"g{(size-1)//1000:03}"/f"m{size-1:06}.py"

        def timed(func):
            wall,cpu = time.perf_counter(),time.process_time()
            value = func()
            return {"seconds":round(time.perf_counter()-wall,6),"cpu_seconds":round(time.process_time()-cpu,6)},value

        with store.connect(path,root,create=True) as db:
            build,first = timed(lambda:store.update(db,root))
            target.write_text("def updated_symbol():\n    return abs(1)\n",encoding="utf-8")
            update,second = timed(lambda:store.update(db,root))
            for item in (root/"g000").glob("m00000?.py"):
                item.write_text(item.read_text(encoding="utf-8")+"\n# refreshed\n",encoding="utf-8")
            multi,third = timed(lambda:store.update(db,root))
            search,result = timed(lambda:query.candidates(db,root,"symbols","updated_symbol",exact=True))
            reference,refs = timed(lambda:query.candidates(db,root,"refs","abs",kind="call",limit=25))
            assert first["parsed"]==size and second["parsed"]==1 and third["parsed"]==10
            assert result["matches"][0]["path"]==target.relative_to(root).as_posix()
            assert len(refs["matches"])==25 and refs["truncated"]
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        result = {"files":size,"build":build,"single":update,"multi":multi,"search":search,
                  "references":reference,"database_bytes":path.stat().st_size}
        try:
            import resource
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            result["peak_rss_bytes"] = rss if sys.platform=="darwin" else rss*1024
        except ImportError:
            result["peak_rss_bytes"] = None
        print(json.dumps(result),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sizes",nargs="*",type=int,default=[100,1000,10000,100000])
    for size in parser.parse_args().sizes:
        measure(size)
