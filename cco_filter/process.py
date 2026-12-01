"""Execute one argv vector and optionally capture bounded, separate streams."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time

from .engine import CAP


@dataclass
class Stream:
    target: object
    data: bytearray = field(default_factory=bytearray)
    overflow: bool = False
    size: int = 0
    lines: int = 0
    last: bytes = b""
    error: bool = False
    stop: threading.Event = field(default_factory=threading.Event)

    def copy(self, pipe):
        with pipe:
            try:
                while True:
                    chunk = pipe.read(65536)
                    if not chunk or self.stop.is_set():
                        break
                    self.size += len(chunk)
                    self.lines += chunk.count(b"\n")
                    self.last = chunk[-1:]
                    if not self.overflow and len(self.data)+len(chunk)<=CAP:
                        self.data.extend(chunk)
                        continue
                    if not self.overflow:
                        self.overflow = True
                        self.emit(self.data)
                        self.data.clear()
                    self.emit(chunk)
            except OSError:
                self.error = True
        if self.last not in (b"",b"\n"):
            self.lines += 1

    def emit(self, data):
        if data:
            self.target.write(data)
            self.target.flush()


def native_argv(args):
    if os.name!="nt":
        return args
    executable = shutil.which(args[0])
    if executable is None and Path(args[0]).is_file():
        executable = args[0]
    if executable is None:
        raise FileNotFoundError("Command executable was not found")
    if Path(executable).suffix.lower() not in (".exe",".com"):
        raise ValueError("Windows requires a native executable. Run batch commands directly or invoke their native interpreter and script.")
    return [os.path.abspath(executable),*args[1:]]


def execute(args, capture, timeout, stdout=None, stderr=None):
    kwargs = {"start_new_session":True} if capture and os.name!="nt" else {}
    if capture:
        kwargs.update(stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
    process = subprocess.Popen(native_argv(args), shell=False, **kwargs)
    streams, workers = [], []
    if capture:
        for pipe,target in ((process.stdout,stdout),(process.stderr,stderr)):
            stream = Stream(target)
            worker = threading.Thread(target=stream.copy,args=(pipe,),daemon=True)
            worker.start()
            streams.append(stream)
            workers.append(worker)

    def send(sig):
        try:
            if kwargs.get("start_new_session"):
                os.killpg(process.pid,sig)
            elif process.poll() is None:
                if os.name=="nt" and sig in (signal.SIGINT,signal.SIGTERM):
                    process.terminate()
                else:
                    process.send_signal(sig)
        except ProcessLookupError:
            pass

    def stop(sig):
        send(sig)
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            if kwargs.get("start_new_session"):
                send(signal.SIGKILL)
            else:
                process.kill()
            process.wait()
        if kwargs.get("start_new_session"):
            send(signal.SIGKILL)  # Release pipes held by children after timeout.

    previous = {}
    if capture:
        def forward(signum, frame):
            send(signum)
        for sig in (signal.SIGTERM,signal.SIGHUP) if hasattr(signal,"SIGHUP") else (signal.SIGTERM,):
            previous[sig] = signal.signal(sig,forward)
    deadline = time.monotonic()+timeout if timeout is not None else None
    try:
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            stop(signal.SIGTERM)
            code = 124
        except KeyboardInterrupt:
            stop(signal.SIGINT)
            code = 130
        for stream,worker in zip(streams,workers):
            grace = max(0,deadline-time.monotonic()) if deadline is not None else None
            worker.join(timeout=2 if code in (124,130) else grace)
            if worker.is_alive():
                if code not in (124,130):
                    stop(signal.SIGTERM)
                    code = 124
                    worker.join(timeout=2)
                if worker.is_alive():
                    stream.stop.set()
                    stream.error = True
    finally:
        for sig,handler in previous.items():
            signal.signal(sig,handler)
    return code,streams


def exit_with(code):
    if code<0 and os.name!="nt":
        number = -code
        if number not in (signal.SIGSTOP,signal.SIGKILL):
            signal.signal(number,signal.SIG_DFL)
        os.kill(os.getpid(),number)
        return 128+number
    return code
