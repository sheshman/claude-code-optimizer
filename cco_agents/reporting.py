"""Local coverage and agent costs from already-collected Phase 2 data."""
from cco_analytics import reporting, store

COVERAGE = ("Only imported request observations are included. Streamed assistant "
            "output counters can be placeholders. Exact whole-tree usage needs native modelUsage.")


def scope_filters(project,session):
    where,params = reporting.filters(session=session)
    if project is not None:
        where += (" AND " if where else " WHERE ")+(
            "coalesce(s.project,(SELECT p.project FROM sessions p WHERE p.session=s.parent))=?"
        )
        params.append(project)
    return where,params


def totals(db, project=None, session=None):
    where, params = scope_filters(project,session)
    sql = (
        "SELECT CASE WHEN s.parent IS NULL THEN 'main' ELSE 'subagent' END AS scope,"
        " count(*) AS requests, count(DISTINCT q.session) AS sessions_with_requests, "
        +reporting.token_columns()+
        " FROM requests q JOIN sessions s USING(session)"+where+" GROUP BY scope"
    )
    return [dict(row) for row in db.execute(sql,params)]


def audit(db, project=None, session=None, limit=25):
    where, params = scope_filters(project,session)
    scope = (" AND " if where else " WHERE ")
    calls = list(db.execute(
        """SELECT CASE WHEN s.parent IS NULL THEN 'main' ELSE 'subagent' END AS scope,
        count(*) AS tool_calls,count(CASE WHEN e.tool='Read' THEN 1 END) AS file_reads
        FROM observations e JOIN sessions s ON s.session=e.session"""
        +where+scope+"e.kind='tool_call' GROUP BY scope",params))
    repeated = db.execute(
        """SELECT count(*) FROM (
        SELECT coalesce(s.parent,s.session),e.subject FROM observations e
        JOIN sessions s ON s.session=e.session"""+where+scope+
        """e.kind='tool_call' AND e.tool='Read' AND e.subject IS NOT NULL
        GROUP BY coalesce(s.parent,s.session),e.subject
        HAVING count(DISTINCT e.session)>1
        )""",params).fetchone()[0]
    rows = list(db.execute(
        "SELECT s.session,s.parent,s.duration_seconds FROM sessions s"+where+scope+
        "s.parent IS NOT NULL ORDER BY s.started DESC LIMIT ?",(*params,limit)))
    return {"tokens":totals(db,project,session),"tool_activity":[dict(row) for row in calls],
            "subjects_read_across_session_boundaries":repeated,
            "observed_subagent_sessions":[dict(row) for row in rows],
            "coverage_note":COVERAGE,
            "note":"Context cost and task quality need controlled paired runs. Duplicate reads can be necessary."}


def open_existing(args):
    path = args.database or store.database_path(args.config_dir)
    if not path.is_file():
        raise ValueError("No analytics database. Run cco collect first.")
    return store.connect(path)
