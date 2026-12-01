"""Metadata-only usage and context reports."""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac

from .store import TOKEN_FIELDS

GROUPS = {
    "day": "substr(q.stamp,1,10)",
    "week": "date(q.stamp,'-6 days','weekday 1')",
    "month": "substr(q.stamp,1,7)",
    "project": "s.project",
    "session": "q.session",
    "model": "q.model",
    "request": "q.session||'/'||q.request",
}


def filters(project=None, session=None, model=None, period=None):
    predicates, values = [], []
    for value, column in ((project, "s.project"), (session, "s.session"), (model, "q.model")):
        if value is not None:
            if column == "s.session":
                predicates.append("(s.session=? OR s.parent=?)")
                values.extend((value,value))
            else:
                predicates.append(column+"=?")
                values.append(value)
    if period:
        now = datetime.now(timezone.utc).date()
        start = now if period == "today" else now - timedelta(days=now.weekday()) if period == "week" else now.replace(day=1)
        predicates.extend(("q.stamp>=?","q.stamp<?"))
        values.extend((start.isoformat(), (now+timedelta(days=1)).isoformat()))
    return " WHERE "+" AND ".join(predicates) if predicates else "", values


def token_columns(prefix="q."):
    return ", ".join(
        f"sum({prefix}{field}) AS {field}, count({prefix}{field}) AS {field}_samples, "
        f"round(avg({prefix}{field}),2) AS average_{field}" for field in TOKEN_FIELDS
    )


def usage(db, group=None, project=None, session=None, model=None, period=None, limit=None):
    where, params = filters(project,session,model,period)
    key = GROUPS.get(group)
    grouping = f" GROUP BY {key}" if key else ""
    ranking = "+".join(f"coalesce(sum(q.{field}),0)" for field in TOKEN_FIELDS)
    order = f" ORDER BY {ranking} DESC, bucket" if key else ""
    extra = "q.session,q.request,q.model,q.stamp," if group == "request" else ""
    sql = (
        f"SELECT {key or repr('all')} AS bucket,{extra} count(*) AS requests, "
        f"{token_columns()} FROM requests q JOIN sessions s USING(session)"
        + where + grouping + order
    )
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    salt = bytes.fromhex(db.execute("SELECT value FROM metadata WHERE key='fingerprint_key'").fetchone()[0]) if group == "project" else None
    for row in db.execute(sql,params):
        data = dict(row)
        fields = [data[name] for name in TOKEN_FIELDS]
        if salt is not None:
            data["project_id"] = private_id(salt,data["bucket"]) if data["bucket"] else None
        data["recorded_token_sum"] = sum(x for x in fields if x is not None) if any(x is not None for x in fields) else None
        yield data


def sessions(db, project=None, session=None, agents=False):
    where, params = filters(project,session)
    condition = (" AND " if where else " WHERE ")+"s.parent IS NOT NULL" if agents else ""
    return (dict(row) for row in db.execute(
        """SELECT s.*, (SELECT count(*) FROM requests q WHERE q.session=s.session) AS requests,
        (SELECT count(*) FROM observations e WHERE e.session=s.session AND e.kind='user') AS user_messages,
        (SELECT count(DISTINCT coalesce(e.message,e.identity)) FROM observations e WHERE e.session=s.session AND e.kind='assistant') AS assistant_messages,
        (SELECT count(*) FROM observations e WHERE e.session=s.session AND e.kind='tool_call') AS tool_calls,
        (SELECT count(*) FROM observations e WHERE e.session=s.session AND e.kind='tool_result') AS tool_results,
        (SELECT count(*) FROM observations e WHERE e.session=s.session AND
           (e.kind='error' OR (e.kind='tool_result' AND e.detail='error'))) AS errors
        FROM sessions s"""+where+condition+" ORDER BY s.started DESC", params))


def tools(db, project=None, session=None):
    where, params = filters(project,session)
    scope = (" AND " if where else " WHERE ")+"e.kind='tool_call'"
    return (dict(row) for row in db.execute(
        """SELECT e.tool,count(*) AS calls,count(r.identity) AS recorded_results,
        sum(r.bytes) AS result_text_bytes,max(r.bytes) AS max_result_text_bytes,
        sum(r.lines) AS result_text_lines, sum(CASE WHEN r.detail='error' THEN 1 ELSE 0 END) AS errors
        FROM observations e JOIN sessions s ON s.session=e.session
        LEFT JOIN observations r ON r.session=e.session AND r.identity=e.identity AND r.kind='tool_result'"""
        +where+scope+" GROUP BY e.tool ORDER BY calls DESC,e.tool", params))


def coverage(db):
    row = db.execute("""SELECT count(*) AS sources,coalesce(sum(missing),0) AS missing_sources,
          coalesce(sum(malformed),0) AS malformed_records,coalesce(sum(ignored),0) AS ignored_records,
          coalesce(sum(partial),0) AS pending_records FROM import_sources""").fetchone()
    data = dict(row)
    data["assistant_rows_without_request_or_message_id"] = db.execute(
        "SELECT count(*) FROM events WHERE kind='assistant' AND request IS NULL AND message IS NULL"
    ).fetchone()[0]
    return data


def context(db, project=None, session=None):
    where, params = filters(project,session)
    selector = (" AND " if where else " WHERE ")+"e.kind='tool_call'"
    common = """WITH calls AS (
       SELECT e.session,e.tool,e.subject,e.detail,r.subject AS result_hash,r.bytes AS result_bytes
       FROM observations e JOIN sessions s ON s.session=e.session
       LEFT JOIN observations r ON r.session=e.session AND r.identity=e.identity AND r.kind='tool_result'"""
    common += where+selector+") "
    signals = dict(db.execute(common+"""SELECT count(*) AS tool_calls,
        count(result_bytes) AS tool_calls_with_measured_text_result,
        count(CASE WHEN result_bytes>=65536 THEN 1 END) AS large_tool_outputs,
        count(CASE WHEN tool='Read' AND result_bytes>=32768 THEN 1 END) AS large_read_outputs,
        count(CASE WHEN detail='git-diff' AND result_bytes>=32768 THEN 1 END) AS large_git_diff_outputs,
        count(CASE WHEN detail='default-search-scope' THEN 1 END) AS searches_with_default_scope,
        count(CASE WHEN tool IN ('Agent','Task') THEN 1 END) AS agent_calls
        FROM calls""",params).fetchone())
    for kind, name, key in (
        ("Read","repeated_reads","subject"),
        ("Read","reads_with_identical_returned_text","subject,result_hash"),
        ("Bash","repeated_commands","subject"),
        ("Grep/Glob","repeated_searches","subject"),
    ):
        choices = ("Grep","Glob") if kind == "Grep/Glob" else (kind,)
        marks = ",".join("?" for _ in choices)
        matches = " AND result_hash IS NOT NULL" if "result_hash" in key else ""
        signals[name] = db.execute(
            common+f"""SELECT coalesce(sum(n-1),0) FROM (
            SELECT count(*) AS n FROM calls WHERE tool IN ({marks})
            AND subject IS NOT NULL{matches} GROUP BY session,tool,{key} HAVING count(*)>1)""",
            [*params,*choices],
        ).fetchone()[0]
    scope = (" AND " if where else " WHERE ")
    signals["long_sessions"] = db.execute(
        "SELECT count(*) FROM sessions s"+where+scope+"duration_seconds>=3600",params).fetchone()[0]
    signals["sessions_with_100_or_more_calls"] = db.execute(
        """SELECT count(*) FROM (SELECT e.session FROM observations e JOIN sessions s
        ON s.session=e.session"""+where+scope+"e.kind='tool_call' GROUP BY e.session HAVING count(*)>=100)",params).fetchone()[0]
    series = sorted((item for item in usage(db,"day",project,session) if item["bucket"]),key=lambda x:x["bucket"])[-14:]
    # The timestamp and the request identity stabilize ties across all sources.
    where, params = filters(project,session)
    scope = (" AND " if where else " WHERE ")+"q.stamp IS NOT NULL"
    examples = {}
    for label, order in (("first","ASC"),("last","DESC")):
        sample = db.execute(
            "SELECT q.stamp, q.input_tokens, q.cache_read_input_tokens, q.cache_creation_input_tokens "
            "FROM requests q JOIN sessions s USING(session)"+where+scope+
            f" ORDER BY q.stamp {order}, q.session {order}, q.request {order} LIMIT 1",params,
        ).fetchone()
        examples[label] = dict(sample) if sample else None
    return {
        "usage": next(usage(db,None,project,session)),
        "first_and_last_request_inputs":examples,
        "context_proxy_by_utc_day": series,
        "day_bucket_limit":14,
        "signals": signals,
        "coverage_all_imports": coverage(db),
        "limitations": [
            "Signals flag candidates for review. Repeat reads and agent calls can be necessary.",
            "Returned text size measures bytes and lines of tool results, not source file size or tool tokens.",
            "Matching result text does not establish that a file was unchanged.",
            "Daily request inputs are an activity proxy, not context-window occupancy.",
            "Missing counters, unsupported records, tool token attribution and subscription quota are unavailable.",
        ],
    }


def private_id(key, value):
    return hmac.new(key,value.encode("utf-8"),hashlib.sha256).hexdigest()[:24]


def redact(row, key):
    sensitive = {"project","project_id","session","parent","request","bucket"}
    return {
        name: private_id(key,value)
        if name in sensitive and isinstance(value,str) and (
            name != "bucket" or value.startswith("/") or "\\" in value or "/" in value
        ) else value
        for name,value in row.items()
    }
