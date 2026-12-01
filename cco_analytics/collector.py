"""Best-effort adapter for Claude Code project transcripts."""

from collections import Counter
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat

from .store import TOKEN_FIELDS, transaction

MAX_LINE = 16 * 1024 * 1024
SAMPLE = 4096
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}\Z")
MODEL = re.compile(r"claude[-.][A-Za-z0-9_.:-]{1,140}\Z")
SECRET_PATTERN = re.compile(
    r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"sk-(?:ant-)?[A-Za-z0-9_-]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16}"
)
KNOWN_TOOLS = frozenset(("Read", "Write", "Edit", "MultiEdit", "Bash", "Grep", "Glob",
                         "Agent", "Task", "WebFetch", "WebSearch", "NotebookEdit", "Skill",
                         "LSP", "ToolSearch", "TodoWrite", "TaskCreate", "TaskUpdate"))


def object_value(value):
    return value if isinstance(value, dict) else {}


def identifier(value):
    return value if isinstance(value, str) and ID.fullmatch(value) and not SECRET_PATTERN.search(value) else None


def timestamp(value):
    if isinstance(value, str) and len(value) < 40:
        try:
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if date.tzinfo is not None:
                return date.astimezone(timezone.utc).isoformat(timespec="milliseconds")
        except (ValueError, OverflowError):
            pass
    return None


def number(value):
    return value if type(value) is int and 0 <= value <= 10**12 else None


def fingerprint(key, *values):
    data = json.dumps(values, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hmac.digest(key, data.encode(), "sha256").hex()


def project_path(value):
    if isinstance(value, str) and 0 < len(value) <= 4096 and not any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
        if SECRET_PATTERN.search(value):
            return None
        if value.startswith(("/", "\\\\")) or re.match(r"^[A-Za-z]:[/\\]", value):
            return value
    return None


def tool_subject(key, tool, args):
    if tool == "Read" and isinstance(args.get("file_path"), str):
        return fingerprint(key, args["file_path"]), None
    if tool in ("Bash", "Grep", "Glob"):
        command = args.get("command")
        detail = "git-diff" if tool == "Bash" and isinstance(command, str) and re.match(r"^\s*git\s+diff(?:\s|$)", command) else None
        if tool in ("Grep", "Glob") and not args.get("path"):
            detail = "default-search-scope"
        return fingerprint(key, args), detail
    return None, None


def output_shape(value, key):
    if isinstance(value, str):
        return len(value.encode("utf-8", errors="replace")), value.count("\n") + bool(value), fingerprint(key, value)
    if isinstance(value, list):
        text = [item["text"] for item in value if isinstance(item, dict) and isinstance(item.get("text"), str)]
        if text:
            return sum(len(part.encode("utf-8", errors="replace")) for part in text), sum(part.count("\n")+1 for part in text), fingerprint(key, text)
    return None, None, None


def normalize(record, agent, key, fallback):
    kind = record.get("type")
    if kind not in ("assistant", "user", "system"):
        return
    main = agent[0] if agent else identifier(record.get("sessionId"))
    if not main:
        return
    session = f"{main}/{agent[1]}" if agent else main
    parent = main if agent else None
    stamp = timestamp(record.get("timestamp"))
    project = project_path(record.get("cwd"))
    message = object_value(record.get("message"))
    row_id = identifier(record.get("uuid")) or fallback

    def event(kind, identity, **data):
        return {
            "session": session, "parent": parent, "project": project, "stamp": stamp,
            "kind": kind, "identity": identity, **dict.fromkeys(EXTRA), **data,
        }

    if kind == "system":
        if record.get("level") == "error" or record.get("subtype") == "api_error":
            yield event("error", row_id)
        return
    if kind == "assistant":
        model = message.get("model")
        model = model if isinstance(model, str) and MODEL.fullmatch(model) and not SECRET_PATTERN.search(model) else None
        usage = object_value(message.get("usage"))
        yield event(kind, row_id, request=identifier(record.get("requestId")),
                    message=identifier(message.get("id")), model=model,
                    **{name:number(usage.get(name)) for name in TOKEN_FIELDS})
    content = message.get("content")
    blocks = content if isinstance(content, list) else []
    has_result = False
    for index, block in enumerate(blocks):
        block = object_value(block)
        subtype = block.get("type")
        if kind == "assistant" and subtype == "tool_use":
            name = block.get("name")
            tool = name if isinstance(name, str) and name in KNOWN_TOOLS else "Other"
            subject, detail = tool_subject(key, tool, object_value(block.get("input")))
            call_id = identifier(block.get("id")) or f"{row_id}:{index}"
            yield event("tool_call", call_id, tool=tool, subject=subject, detail=detail)
        elif kind == "user" and subtype == "tool_result":
            has_result = True
            size, lines, digest = output_shape(block.get("content"), key)
            call_id = identifier(block.get("tool_use_id")) or f"{row_id}:{index}"
            yield event("tool_result", call_id, bytes=size, lines=lines, subject=digest,
                        detail="error" if block.get("is_error") is True else None)
    if kind == "user" and (not has_result or any(isinstance(b, dict) and b.get("type") == "text" for b in blocks)):
        if not record.get("isMeta"):
            yield event("user", row_id)


EXTRA = ("request", "message", "model", "tool", "subject", "detail", "bytes", "lines", *TOKEN_FIELDS)
COLUMNS = ("source", "offset", "session", "parent", "project", "kind", "stamp", "identity", *EXTRA)
INSERT = f"INSERT INTO events ({','.join(COLUMNS)}) VALUES ({','.join(':'+key for key in COLUMNS)})"


def is_link(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return True
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info,"st_file_attributes",0) & getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)
    )


def transcript_files(root):
    def fail(error):
        raise error

    for directory, dirs, names in os.walk(root, followlinks=False, onerror=fail):
        base = Path(directory)
        depth = len(base.relative_to(root).parts)
        if depth >= 3:
            dirs.clear()
        elif depth == 2:
            dirs[:] = [name for name in dirs if name == "subagents"]
        elif depth == 1:
            dirs[:] = [name for name in dirs if identifier(name)]
        dirs[:] = sorted(name for name in dirs if not is_link(base/name))
        if depth not in (1,3):
            continue
        for name in sorted(names):
            path = base/name
            try:
                regular = path.suffix == ".jsonl" and not is_link(path) and path.is_file()
            except FileNotFoundError:
                continue
            if not regular:
                continue
            if depth == 1 and ".orphaned-" not in name:
                yield path, None
            elif depth == 3 and path.stem.startswith("agent-"):
                agent = identifier(path.stem[6:])
                parent = identifier(base.parent.name)
                if agent and parent:
                    yield path, (parent,agent)


def checkpoint(stream, offset):
    stream.seek(0)
    prefix = stream.read(min(offset, SAMPLE))
    stream.seek(max(0, offset-SAMPLE))
    suffix = stream.read(min(offset, SAMPLE))
    return hashlib.sha256(prefix+suffix).hexdigest()


def lines_until(stream, limit):
    while stream.tell() < limit:
        offset = stream.tell()
        line = stream.readline(min(MAX_LINE + 1, limit-offset))
        if len(line) > MAX_LINE:
            while not line.endswith(b"\n") and stream.tell() < limit:
                line = stream.readline(min(SAMPLE, limit-stream.tell()))
            yield offset, stream.tell(), None, line.endswith(b"\n")
        else:
            yield offset, stream.tell(), line, line.endswith(b"\n")


def import_file(db, root, path, agent, key, full):
    relative = fingerprint(key, path.relative_to(root).as_posix())
    source_root = fingerprint(key, str(root))
    fd = os.open(path, os.O_RDONLY | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_BINARY",0) | getattr(os,"O_NONBLOCK",0))
    with os.fdopen(fd,"rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Transcript is no longer a regular file")
        identity = f"{info.st_dev}:{info.st_ino}"
        saved = db.execute("SELECT * FROM import_sources WHERE root=? AND path=?", (source_root,relative)).fetchone()
        if saved and not full and saved["identity"] == identity and saved["size"] == info.st_size and saved["mtime"] == info.st_mtime_ns:
            db.execute("UPDATE import_sources SET missing=0 WHERE id=? AND missing=1", (saved["id"],))
            return Counter(files=1, unchanged=1, partial=saved["partial"])
        if saved is None:
            cursor = db.execute("INSERT INTO import_sources(root,path,identity) VALUES (?,?,?)", (source_root,relative,identity))
            source = cursor.lastrowid
        else:
            source = saved["id"]
        offset = 0
        malformed = ignored = 0
        if saved:
            offset = saved["offset"]
            append = (not full and saved["identity"] == identity and info.st_size > saved["size"]
                      and info.st_size >= offset and checkpoint(stream, offset) == saved["fingerprint"])
            if append:
                malformed, ignored = saved["malformed"], saved["ignored"]
            else:
                db.execute("DELETE FROM events WHERE source=?", (source,))
                offset = 0
        stream.seek(offset)
        counters = Counter(files=1)
        partial = 0
        batch = []
        for position, end, line, complete in lines_until(stream, info.st_size):
            if not complete:
                partial = 1
                break
            offset = end
            counters["records"] += 1
            try:
                record = json.loads(line) if line else None
                if not isinstance(record, dict):
                    raise ValueError()
                fallback = hashlib.sha256(line).hexdigest() if not identifier(record.get("uuid")) else None
                rows = list(normalize(record, agent, key, fallback))
            except (ValueError, RecursionError, OverflowError):
                malformed += 1
                counters["malformed"] += 1
                continue
            if not rows:
                ignored += 1
                counters["ignored"] += 1
            for index, row in enumerate(rows):
                # A transcript position can hold multiple content blocks. Reserve one
                # slot per emitted event by using a compound textual offset.
                batch.append({**row, "source":source, "offset":f"{position}:{index}"})
            if len(batch) >= 1000:
                db.executemany(INSERT, batch)
                batch.clear()
        if batch:
            db.executemany(INSERT, batch)
        counters["partial"] = partial
        db.execute("""UPDATE import_sources SET identity=?,offset=?,fingerprint=?,size=?,mtime=?,
            malformed=?,ignored=?,partial=?,missing=0 WHERE id=?""",
            (identity,offset,checkpoint(stream,offset),info.st_size,info.st_mtime_ns,malformed,ignored,partial,source))
        return counters


def collect(db, root, full=False):
    root = root.resolve()
    if not root.is_dir():
        raise ValueError("Transcript directory does not exist. Pass --source with a Claude projects directory.")
    summary = Counter()
    with transaction(db):
        key = bytes.fromhex(db.execute("SELECT value FROM metadata WHERE key='fingerprint_key'").fetchone()[0])
        source_root = fingerprint(key, str(root))
        db.execute("UPDATE import_sources SET missing=1 WHERE root=? AND missing=0", (source_root,))
        for path, agent in transcript_files(root):
            try:
                summary.update(import_file(db, root, path, agent, key, full))
            except FileNotFoundError:
                continue
        summary["missing"] = db.execute("SELECT count(*) FROM import_sources WHERE root=? AND missing=1", (source_root,)).fetchone()[0]
    return {name:summary[name] for name in ("files","unchanged","records","malformed","ignored","partial","missing")}
