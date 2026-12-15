"""DuckDB stand-in for Snowflake: CTL control plane + STG / RAW / OFL layers."""
import threading
from contextlib import contextmanager

import duckdb

from .config import WAREHOUSE_DB

CTL_DDL = """
CREATE SCHEMA IF NOT EXISTS ctl; CREATE SCHEMA IF NOT EXISTS stg;
CREATE SCHEMA IF NOT EXISTS raw; CREATE SCHEMA IF NOT EXISTS ofl;
CREATE TABLE IF NOT EXISTS ctl.source_registry(object_key VARCHAR PRIMARY KEY, source_system VARCHAR,
  object_name VARCHAR, pattern VARCHAR, load_type VARCHAR, primary_keys VARCHAR, watermark_column VARCHAR,
  lookback_minutes INTEGER, stg_table VARCHAR, raw_table VARCHAR, schema_policy VARCHAR, volume_drop_pct INTEGER,
  schedule VARCHAR, config VARCHAR, active BOOLEAN, created_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS ctl.expected_schema(object_key VARCHAR, column_name VARCHAR, data_type VARCHAR,
  is_nullable BOOLEAN, is_pk BOOLEAN, ordinal INTEGER, origin VARCHAR);
CREATE TABLE IF NOT EXISTS ctl.watermark(object_key VARCHAR PRIMARY KEY, last_hwm TIMESTAMP, last_batch_id VARCHAR,
  updated_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS ctl.run_log(batch_id VARCHAR PRIMARY KEY, object_key VARCHAR, status VARCHAR,
  window_from TIMESTAMP, window_to TIMESTAMP, file_path VARCHAR, source_rows BIGINT, loaded_rows BIGINT,
  inserted BIGINT, updated BIGINT, deleted BIGINT, error_message VARCHAR, started_at TIMESTAMP, ended_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS ctl.dq_result(batch_id VARCHAR, object_key VARCHAR, check_name VARCHAR,
  column_name VARCHAR, result VARCHAR, detail VARCHAR, checked_at TIMESTAMP DEFAULT current_timestamp);
CREATE TABLE IF NOT EXISTS ctl.kafka_offsets(topic VARCHAR PRIMARY KEY, next_offset BIGINT);
CREATE TABLE IF NOT EXISTS ctl.alerts(ts TIMESTAMP DEFAULT current_timestamp, object_key VARCHAR, severity VARCHAR,
  message VARCHAR);
"""

_lock = threading.RLock()
_con = None


def _get():
    global _con
    if _con is None:
        _con = duckdb.connect(str(WAREHOUSE_DB))
        _con.execute(CTL_DDL)
    return _con


@contextmanager
def wh():
    with _lock:
        cur = _get().cursor()
        try:
            yield cur
        finally:
            cur.close()


def df(sql, params=None):
    with wh() as c:
        return c.execute(sql, params or []).df()


def one(sql, params=None):
    with wh() as c:
        return c.execute(sql, params or []).fetchone()


def run(sql, params=None):
    with wh() as c:
        c.execute(sql, params or [])


def alert(key, severity, message):
    run("INSERT INTO ctl.alerts(object_key, severity, message) VALUES (?,?,?)", [key, severity, message])


def registry(key):
    d = df("SELECT * FROM ctl.source_registry WHERE object_key=?", [key])
    return None if d.empty else d.iloc[0].to_dict()


def expected(key):
    return df("SELECT * FROM ctl.expected_schema WHERE object_key=? ORDER BY ordinal", [key]).to_dict("records")


def columns(schema, table):
    return [r[0] for r in df("SELECT column_name FROM information_schema.columns WHERE table_schema=? AND "
                              "table_name=? ORDER BY ordinal_position", [schema, table]).itertuples(index=False)]


def table_exists(schema, table):
    return one("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=? AND table_name=?",
               [schema, table])[0] > 0


def log_run(batch_id, key, status, **f):
    cols = ["batch_id", "object_key", "status", "started_at"] + list(f)
    with wh() as c:
        c.execute(f"INSERT INTO ctl.run_log({','.join(cols)}) VALUES (?,?,?,current_timestamp{',?' * len(f)})",
                  [batch_id, key, status, *f.values()])


def update_run(batch_id, status=None, end=False, **f):
    if status:
        f["status"] = status
    sets = [f"{k}=?" for k in f] + (["ended_at=current_timestamp"] if end else [])
    with wh() as c:
        c.execute(f"UPDATE ctl.run_log SET {', '.join(sets)} WHERE batch_id=?", [*f.values(), batch_id])


def dq(batch_id, key, check, column, result, detail=""):
    run("INSERT INTO ctl.dq_result(batch_id, object_key, check_name, column_name, result, detail) "
        "VALUES (?,?,?,?,?,?)", [batch_id, key, check, column, result, detail])
