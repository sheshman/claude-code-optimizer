"""Reproduce the offline JSONL throughput measurements.

Run from the repository root with python tests/measure_analytics.py.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def worker(phase, database, transcripts):
    import time
    try:
        import resource
    except ImportError:
        resource = None

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from cco_analytics import collector, reporting, store

    started = time.perf_counter()
    with store.connect(database) as connection:
        if phase == "report":
            result = next(reporting.usage(connection))
        else:
            result = collector.collect(connection, transcripts)
    seconds = time.perf_counter() - started
    rss = None
    if resource is not None:
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        rss = rss if sys.platform == "darwin" else rss*1024
    print(json.dumps({"seconds":round(seconds,4),"peak_rss_bytes":rss,"result":result}))


def write_records(file, size):
    record = {"type":"assistant","timestamp":"2026-01-01T12:00:00Z",
              "sessionId":"perf-session","cwd":"/synthetic/project",
              "message":{"model":"claude-test","usage":{"input_tokens":3,"output_tokens":7,
                         "cache_creation_input_tokens":11,"cache_read_input_tokens":13}}}
    for index in range(size):
        request = index//2
        record["uuid"] = f"entry-{index}"
        record["requestId"] = f"req-{request}"
        record["message"]["id"] = f"msg-{request}"
        file.write(json.dumps(record,separators=(",",":")).encode()+b"\n")


def measure(size):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        transcripts = root/"projects"
        project = transcripts/"project"
        project.mkdir(parents=True)
        source = project/"session.jsonl"
        database = root/"analytics.sqlite3"
        with source.open("wb") as output:
            write_records(output,size)

        def invoke(phase):
            text = subprocess.check_output([sys.executable,__file__,"--worker",phase,
                                            str(database),str(transcripts)],text=True)
            return json.loads(text)

        initial = invoke("import")
        size_bytes = database.stat().st_size
        with source.open("ab") as output:
            write_records(output,100)
            output.write(b'bad-json\n{"type":')
        incremental = invoke("import")
        report = invoke("report")
        assert initial["result"]["records"] == size
        assert incremental["result"]["records"] == 101
        assert incremental["result"]["malformed"] == 1
        assert incremental["result"]["partial"] == 1
        result = report["result"]
        assert result["requests"] == size//2
        assert result["input_tokens"] == (size//2)*3
        assert result["output_tokens"] == (size//2)*7
        assert result["cache_creation_input_tokens"] == (size//2)*11
        assert result["cache_read_input_tokens"] == (size//2)*13
        def elapsed(item):
            return {key:value for key,value in item.items() if key!="result"}
        print(json.dumps({"records":size,"initial":elapsed(initial),
                          "incremental":elapsed(incremental),"report":elapsed(report),
                          "database_bytes":size_bytes,"unique_requests":result["requests"],
                          "malformed":1,"pending":1}),flush=True)


if __name__ == "__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--worker":
        worker(sys.argv[2],Path(sys.argv[3]),Path(sys.argv[4]))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("sizes",nargs="*",type=int,default=[1000,10000,100000,1000000])
        for count in parser.parse_args().sizes:
            measure(count)
