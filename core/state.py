"""Portal workflow state (SQLite): requests, parallel approvals, events, PRs."""
import datetime as dt
import json
import sqlite3
from contextlib import contextmanager

from .config import PORTAL_DB

DDL = """
CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, object TEXT, status TEXT,
  requester TEXT, meta TEXT, schema_json TEXT, schedule_json TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS approvals(request_id INTEGER, role TEXT, status TEXT, rule TEXT, comment TEXT, ts TEXT,
  PRIMARY KEY(request_id, role));
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, request_id INTEGER, ts TEXT, status TEXT,
  message TEXT);
CREATE TABLE IF NOT EXISTS prs(id INTEGER PRIMARY KEY AUTOINCREMENT, request_id INTEGER, number INTEGER, branch TEXT,
  title TEXT, status TEXT, url TEXT, files TEXT, diff TEXT, created_at TEXT, merged_at TEXT);
CREATE TABLE IF NOT EXISTS scenarios(object_key TEXT PRIMARY KEY, scenario TEXT);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
"""
OPEN_STATUSES = ("SUBMITTED", "PENDING_APPROVAL", "APPROVED", "PR_OPEN", "MERGED")
JSON_COLS = ("meta", "schema_json", "schedule_json", "files")


def now():
    return dt.datetime.now().isoformat(sep=" ", timespec="seconds")


@contextmanager
def db():
    con = sqlite3.connect(PORTAL_DB, check_same_thread=False, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init():
    with db() as c:
        c.executescript(DDL)
        cols = [r[1] for r in c.execute("PRAGMA table_info(requests)")]
        if "request_type" not in cols:
            c.execute("ALTER TABLE requests ADD COLUMN request_type TEXT DEFAULT 'ONBOARD'")


def get_setting(k, default=None):
    with db() as c:
        row = c.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
    return row[0] if row else default


def set_setting(k, v):
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (k, v))


def open_request_for(source, obj):
    with db() as c:
        row = c.execute(f"SELECT id FROM requests WHERE source=? AND object=? AND status IN "
                        f"({','.join('?' * len(OPEN_STATUSES))})", (source, obj, *OPEN_STATUSES)).fetchone()
    return row[0] if row else None


def _d(row):
    if row is None:
        return None
    d = dict(row)
    for k in JSON_COLS:
        if d.get(k):
            d[k] = json.loads(d[k])
    return d


def _j(v):
    return json.dumps(v) if isinstance(v, (dict, list)) else v


def create_request(source, obj, requester, meta, schema, schedule, request_type="ONBOARD"):
    with db() as c:
        cur = c.execute("INSERT INTO requests(source, object, status, requester, meta, schema_json, schedule_json, "
                        "created_at, updated_at, request_type) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (source, obj, "SUBMITTED", requester, _j(meta), _j(schema), _j(schedule), now(), now(),
                         request_type))
        rid = cur.lastrowid
    what = "onboarding of" if request_type == "ONBOARD" else "schema change for"
    add_event(rid, "SUBMITTED", f"{requester} requested {what} {source}.{obj}")
    return rid


def update_request(rid, **fields):
    fields["updated_at"] = now()
    sets = ", ".join(f"{k}=?" for k in fields)
    with db() as c:
        c.execute(f"UPDATE requests SET {sets} WHERE id=?", (*[_j(v) for v in fields.values()], rid))


def set_status(rid, status, message):
    update_request(rid, status=status)
    add_event(rid, status, message)


def get_request(rid):
    with db() as c:
        return _d(c.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone())


def list_requests(statuses=None):
    q, args = "SELECT * FROM requests", ()
    if statuses:
        q += f" WHERE status IN ({','.join('?' * len(statuses))})"
        args = tuple(statuses)
    with db() as c:
        return [_d(r) for r in c.execute(q + " ORDER BY id DESC", args)]


def add_event(rid, status, message):
    with db() as c:
        c.execute("INSERT INTO events(request_id, ts, status, message) VALUES (?,?,?,?)", (rid, now(), status, message))


def events(rid):
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM events WHERE request_id=? ORDER BY id", (rid,))]


def set_approvals(rid, routes):
    with db() as c:
        c.execute("DELETE FROM approvals WHERE request_id=?", (rid,))
        c.executemany("INSERT INTO approvals VALUES (?,?,?,?,?,?)",
                      [(rid, r["role"], r["status"], r["rule"], r.get("comment", ""), now()) for r in routes])


def approvals(rid):
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM approvals WHERE request_id=? ORDER BY role", (rid,))]


def pending_for_role(role):
    with db() as c:
        ids = [r[0] for r in c.execute("SELECT a.request_id FROM approvals a JOIN requests r ON r.id=a.request_id "
                                       "WHERE a.role=? AND a.status='PENDING' AND r.status='PENDING_APPROVAL'",
                                       (role,))]
    return [get_request(i) for i in ids]


def decide(rid, role, status, comment):
    with db() as c:
        c.execute("UPDATE approvals SET status=?, comment=?, ts=? WHERE request_id=? AND role=?",
                  (status, comment, now(), rid, role))


def create_pr(rid, number, branch, title, url, files, diff):
    with db() as c:
        cur = c.execute("INSERT INTO prs(request_id, number, branch, title, status, url, files, diff, created_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?)", (rid, number, branch, title, "OPEN", url, _j(files), diff, now()))
        return cur.lastrowid


def update_pr(pr_id, **fields):
    sets = ", ".join(f"{k}=?" for k in fields)
    with db() as c:
        c.execute(f"UPDATE prs SET {sets} WHERE id=?", (*[_j(v) for v in fields.values()], pr_id))


def get_pr(pr_id):
    with db() as c:
        return _d(c.execute("SELECT * FROM prs WHERE id=?", (pr_id,)).fetchone())


def list_prs():
    with db() as c:
        return [_d(r) for r in c.execute("SELECT * FROM prs ORDER BY id DESC")]


def pr_for_request(rid):
    with db() as c:
        return _d(c.execute("SELECT * FROM prs WHERE request_id=? ORDER BY id DESC", (rid,)).fetchone())


def set_scenario(key, scenario):
    with db() as c:
        c.execute("INSERT OR REPLACE INTO scenarios VALUES (?,?)", (key, scenario))


def pop_scenario(key):
    with db() as c:
        row = c.execute("SELECT scenario FROM scenarios WHERE object_key=?", (key,)).fetchone()
        c.execute("DELETE FROM scenarios WHERE object_key=?", (key,))
    return row[0] if row else "normal"


def peek_scenario(key):
    with db() as c:
        row = c.execute("SELECT scenario FROM scenarios WHERE object_key=?", (key,)).fetchone()
    return row[0] if row else "normal"
