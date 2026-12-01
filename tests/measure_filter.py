"""Reproduce synthetic output measurements in fresh processes.

Run python tests/measure_filter.py from the repository root.
"""
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cco_filter.metrics import PRESERVE_WHOLE_OUTPUT, measure, scenarios


def worker(name,mode):
    try:
        import resource
    except ImportError:
        resource = None

    family,stdout,stderr,code = scenarios()[name]
    data = measure(stdout,stderr,family,mode,code,name in PRESERVE_WHOLE_OUTPUT)
    data.update(name=name,mode=mode,peak_rss_bytes=None)
    if resource is not None:
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        data["peak_rss_bytes"] = rss if sys.platform=="darwin" else rss*1024
    print(json.dumps(data))


if __name__=="__main__":
    if len(sys.argv)>1:
        worker(*sys.argv[1:])
    else:
        for name in scenarios():
            for mode in ("off","conservative","balanced"):
                result = subprocess.check_output([sys.executable,__file__,name,mode],text=True)
                entry = json.loads(result)
                assert entry["critical_preserved"] and entry["stderr_preserved"]
                print(result,end="",flush=True)
