"""Runtime loaders — the Python/DuckDB equivalent of CTL.SP_LOAD_BATCH and friends."""
import csv
import datetime as dt
import json
import shutil
from pathlib import Path

import pandas as pd

from . import broker, warehouse as wh
from .config import LANDING, QUARANTINE

ACTIVE = ("STARTED", "EXTRACTED", "LOADING")


def busy(key, minutes=10):
    return wh.one(f"SELECT COUNT(*) FROM ctl.run_log WHERE object_key=? AND status IN {ACTIVE} "
                  f"AND started_at > current_timestamp - INTERVAL {minutes} MINUTE", [key])[0] > 0


def _fail(batch_id, key, status, msg, **f):
    wh.update_run(batch_id, status, end=True, error_message=msg, **f)
    wh.alert(key, "ERROR", f"{batch_id}: {status} — {msg}")
    return status


def _pk(reg):
    return [p for p in (reg["primary_keys"] or "").split(",") if p]


def schema_gate(batch_id, key, reg, actual_cols, evolve_tables):
    """Compare actual columns with ctl.expected_schema by NAME. Returns a failure status or None."""
    expected = [e["column_name"] for e in wh.expected(key)]
    missing = [c for c in expected if c not in actual_cols]
    new = [c for c in actual_cols if c not in expected]
    strict = reg["schema_policy"] == "STRICT"
    for c in missing:
        wh.dq(batch_id, key, "SCHEMA_MISSING_COLUMN", c, "FAIL", "expected column not in source")
    for c in new:
        wh.dq(batch_id, key, "SCHEMA_NEW_COLUMN", c, "FAIL" if strict else "WARN", f"policy={reg['schema_policy']}")
    if not missing and not new:
        wh.dq(batch_id, key, "SCHEMA_MATCH", None, "PASS", f"{len(expected)} columns matched by name")
    if missing or (new and strict):
        return _fail(batch_id, key, "FAILED_SCHEMA", f"missing={missing} new={new}")
    if new:
        n = len(expected)
        with wh.wh() as c:
            for i, col in enumerate(new, n + 1):
                for t in evolve_tables:
                    c.execute(f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS {col} VARCHAR")
                c.execute("INSERT INTO ctl.expected_schema VALUES (?,?,'VARCHAR',TRUE,FALSE,?,'AUTO_ADDED')", [key, col, i])
        wh.alert(key, "INFO", f"Schema evolved (ADD_COLUMNS): added {new}")
    return None


def dq_checks(batch_id, key, reg, table, grain_extra=None):
    """PK not-null, PK unique, type castability. Returns list of failed check names."""
    pk, failed = _pk(reg), []
    nulls = wh.one(f"SELECT COUNT(*) FROM {table} WHERE " +
                   " OR ".join(f"{p} IS NULL OR trim({p})=''" for p in pk))[0]
    grain = pk + ([grain_extra] if grain_extra else [])
    dups = wh.one(f"SELECT COUNT(*) FROM (SELECT {','.join(grain)} FROM {table} GROUP BY ALL HAVING COUNT(*)>1)")[0]
    checks = [("PK_NOT_NULL", ",".join(pk), nulls, f"{nulls} null keys"),
              ("PK_UNIQUE", ",".join(grain), dups, f"{dups} duplicate keys")]
    for e in wh.expected(key):
        if e["data_type"] != "VARCHAR":
            col, t = e["column_name"], e["data_type"]
            bad = wh.one(f"SELECT COUNT(*) FROM {table} WHERE {col} IS NOT NULL AND trim({col})<>'' "
                         f"AND TRY_CAST({col} AS {t}) IS NULL")[0]
            checks.append((f"TYPE_{t.split('(')[0]}", col, bad, f"{bad} values not castable to {t}"))
    for name, col, bad, detail in checks:
        wh.dq(batch_id, key, name, col, "FAIL" if bad else "PASS", detail)
        if bad:
            failed.append(f"{name}({col})")
    return failed


# ---------------------------------------------------------------- batch CSV (FINEOS)
def quarantine(batch_id, folder, key):
    dest = QUARANTINE / Path(folder).relative_to(LANDING)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(folder), str(dest))
    wh.update_run(batch_id, file_path=str(dest))


def load_batch(batch_id):
    rl = wh.df("SELECT * FROM ctl.run_log WHERE batch_id=?", [batch_id]).iloc[0]
    key, folder = rl.object_key, Path(rl.file_path)
    reg = wh.registry(key)
    wh.update_run(batch_id, "LOADING")
    try:
        with open(sorted(folder.glob("*.csv"))[0], newline="") as f:
            header = next(csv.reader(f), [])
        actual = {h.strip().upper(): h for h in header}
        status = schema_gate(batch_id, key, reg, list(actual), [reg["stg_table"], reg["raw_table"]])
        if status:
            quarantine(batch_id, folder, key)
            return status
        cols = [e["column_name"] for e in wh.expected(key)]
        if rl.source_rows == 0:
            return _publish_batch(batch_id, key, rl, reg, 0)
        select = ", ".join(f'"{actual[c]}" AS {c}' for c in cols)
        path = str(folder / "*.csv").replace("'", "''")
        with wh.wh() as c:
            c.execute(f"DELETE FROM {reg['stg_table']}")
            c.execute(f"INSERT INTO {reg['stg_table']} BY NAME SELECT {select}, filename AS _source_file, "
                      f"current_timestamp AS _ingest_ts, ? AS _batch_id FROM read_csv('{path}', header=true, "
                      f"all_varchar=true, filename=true)", [batch_id])
        loaded = wh.one(f"SELECT COUNT(*) FROM {reg['stg_table']}")[0]
        failed = [] if loaded == rl.source_rows else ["ROW_COUNT"]
        wh.dq(batch_id, key, "ROW_COUNT", None, "PASS" if not failed else "FAIL",
              f"source={rl.source_rows} loaded={loaded}")
        failed += dq_checks(batch_id, key, reg, reg["stg_table"], reg["watermark_column"])
        if failed:
            quarantine(batch_id, folder, key)
            return _fail(batch_id, key, "FAILED_DQ", ", ".join(failed), loaded_rows=loaded)
        return _publish_batch(batch_id, key, rl, reg, loaded)
    except Exception as e:
        return _fail(batch_id, key, "FAILED", str(e)[:500])


def _publish_batch(batch_id, key, rl, reg, loaded):
    """RAW append + watermark + run log in ONE transaction."""
    with wh.wh() as c:
        c.execute("BEGIN TRANSACTION")
        try:
            if loaded:
                c.execute(f"INSERT INTO {reg['raw_table']} BY NAME SELECT * FROM {reg['stg_table']}")
            c.execute("UPDATE ctl.watermark SET last_hwm=?, last_batch_id=?, updated_at=current_timestamp "
                      "WHERE object_key=?", [rl.window_to, batch_id, key])
            c.execute("UPDATE ctl.run_log SET status='SUCCESS', loaded_rows=?, inserted=?, "
                      "ended_at=current_timestamp WHERE batch_id=?", [loaded, loaded, batch_id])
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    return "SUCCESS"


def replay(batch_id):
    rl = wh.df("SELECT * FROM ctl.run_log WHERE batch_id=?", [batch_id]).iloc[0]
    src = Path(rl.file_path)
    if QUARANTINE in src.parents:
        dest = LANDING / src.relative_to(QUARANTINE)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        wh.update_run(batch_id, file_path=str(dest))
    wh.run("DELETE FROM ctl.dq_result WHERE batch_id=?", [batch_id])
    wh.update_run(batch_id, "EXTRACTED", error_message=None)
    return load_batch(batch_id)


def load_pending(min_age_seconds=20):
    ids = wh.df(f"SELECT batch_id FROM ctl.run_log WHERE status='EXTRACTED' AND "
                f"started_at < current_timestamp - INTERVAL {min_age_seconds} SECOND ORDER BY started_at")
    return {b: load_batch(b) for b in ids["batch_id"]}


# ---------------------------------------------------------------- snapshot (Workday / OpenFlow)
def load_snapshot(batch_id, key, entries):
    reg = wh.registry(key)
    ofl, raw, pk = f"ofl.{key}", reg["raw_table"], _pk(reg)
    try:
        frame = pd.DataFrame(entries)
        frame.columns = [c.upper() for c in frame.columns]
        frame = frame.astype(object).where(frame.notna(), None).astype(str).replace({"None": None})
        with wh.wh() as c:  # connector behaviour: truncate + reload, columns inferred from the data
            if len(frame.columns):
                c.register("_snap", frame)
                c.execute(f"CREATE OR REPLACE TABLE {ofl} AS SELECT * FROM _snap")
                c.unregister("_snap")
            elif wh.table_exists("ofl", key):
                c.execute(f"DELETE FROM {ofl}")
            else:
                cols = ", ".join(f"{e['column_name']} VARCHAR" for e in wh.expected(key))
                c.execute(f"CREATE TABLE {ofl} ({cols})")
        rows = wh.one(f"SELECT COUNT(*) FROM {ofl}")[0]
        wh.update_run(batch_id, source_rows=rows)
        status = schema_gate(batch_id, key, reg, wh.columns("ofl", key), [raw])
        if status:
            return status
        prev = wh.one("SELECT source_rows FROM ctl.run_log WHERE object_key=? AND status='SUCCESS' "
                      "ORDER BY started_at DESC LIMIT 1", [key])
        limit = reg["volume_drop_pct"] or 10
        if rows == 0:
            wh.dq(batch_id, key, "GUARD_EMPTY", None, "FAIL", "report returned 0 rows")
            return _fail(batch_id, key, "FAILED_GUARD", "Empty report — RAW left untouched")
        if prev and prev[0] and rows < prev[0] * (1 - limit / 100):
            wh.dq(batch_id, key, "GUARD_VOLUME_DROP", None, "FAIL", f"{prev[0]} → {rows} (> {limit}% drop)")
            return _fail(batch_id, key, "FAILED_GUARD", f"Row count dropped {prev[0]} → {rows}")
        wh.dq(batch_id, key, "GUARD_VOLUME", None, "PASS", f"previous={prev[0] if prev else '-'} current={rows}")
        failed = dq_checks(batch_id, key, reg, ofl)
        if failed:
            return _fail(batch_id, key, "FAILED_DQ", ", ".join(failed), loaded_rows=rows)
        return _apply_changes(batch_id, key, ofl, raw, pk, rows)
    except Exception as e:
        return _fail(batch_id, key, "FAILED", str(e)[:500])


def _apply_changes(batch_id, key, ofl, raw, pk, rows):
    """Turn a full snapshot into change rows (I/U/D) using row hashes."""
    cols = [e["column_name"] for e in wh.expected(key)]
    h = "md5(concat_ws('|', " + ", ".join(f"coalesce({c}, '∅')" for c in cols) + "))"
    on = " AND ".join(f"o.{p} = l.{p}" for p in pk)
    with wh.wh() as c:
        c.execute("BEGIN TRANSACTION")
        try:
            c.execute(f"CREATE OR REPLACE TEMP TABLE _latest AS SELECT * FROM {raw} "
                      f"QUALIFY ROW_NUMBER() OVER (PARTITION BY {','.join(pk)} ORDER BY _ingest_ts DESC) = 1")
            c.execute(f"CREATE OR REPLACE TEMP TABLE _chg AS SELECT o.*, CASE WHEN l.{pk[0]} IS NULL OR "
                      f"l._op_type='D' THEN 'I' ELSE 'U' END AS _op_type, o._h AS _row_hash FROM "
                      f"(SELECT {','.join(cols)}, {h} AS _h FROM {ofl}) o LEFT JOIN _latest l ON {on} "
                      f"WHERE l.{pk[0]} IS NULL OR l._op_type='D' OR l._row_hash <> o._h")
            ins, upd = c.execute("SELECT COUNT_IF(_op_type='I'), COUNT_IF(_op_type='U') FROM _chg").fetchone()
            c.execute(f"INSERT INTO {raw} BY NAME SELECT * EXCLUDE (_h), ? AS _batch_id, current_date AS "
                      f"_snapshot_date, current_timestamp AS _ingest_ts FROM _chg", [batch_id])
            c.execute(f"CREATE OR REPLACE TEMP TABLE _del AS SELECT l.* FROM _latest l WHERE l._op_type <> 'D' "
                      f"AND NOT EXISTS (SELECT 1 FROM {ofl} o WHERE {on})")
            dels = c.execute("SELECT COUNT(*) FROM _del").fetchone()[0]
            c.execute(f"INSERT INTO {raw} BY NAME SELECT * EXCLUDE (_op_type, _batch_id, _snapshot_date, _ingest_ts), "
                      f"'D' AS _op_type, ? AS _batch_id, current_date AS _snapshot_date, "
                      f"current_timestamp AS _ingest_ts FROM _del", [batch_id])
            c.execute("UPDATE ctl.run_log SET status='SUCCESS', loaded_rows=?, inserted=?, updated=?, deleted=?, "
                      "ended_at=current_timestamp WHERE batch_id=?", [rows, ins, upd, dels, batch_id])
            c.execute("UPDATE ctl.watermark SET last_hwm=current_timestamp, last_batch_id=?, "
                      "updated_at=current_timestamp WHERE object_key=?", [batch_id, key])
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    return "SUCCESS"


# ---------------------------------------------------------------- CDC stream (Navalink / Kafka)
OPS = {"r": "R", "c": "I", "u": "U", "d": "D"}
DLQ = "dlq.navalink"


def consume_stream(key):
    reg = wh.registry(key)
    cfg = json.loads(reg["config"])
    topic, raw = cfg["kafka"]["topic"], reg["raw_table"]
    off = wh.one("SELECT next_offset FROM ctl.kafka_offsets WHERE topic=?", [topic])
    msgs = broker.consume(topic, off[0] if off else 0)
    if not msgs:
        return "NO_NEW_MESSAGES"
    batch_id = f"{reg['object_name']}_{dt.datetime.now():%Y%m%d%H%M%S%f}"
    wh.log_run(batch_id, key, "STARTED", source_rows=len(msgs))
    rows, bad = [], []
    for offset, line in msgs:
        try:
            p = json.loads(line)["payload"]
            rec = p["after"] if p["op"] != "d" else p["before"]
            rows.append({**{k.upper(): v for k, v in rec.items()}, "_op_type": OPS[p["op"]],
                         "_lsn": p["source"]["change_lsn"], "_source_ts": dt.datetime.fromtimestamp(p["ts_ms"] / 1000),
                         "_topic": topic, "_offset": offset})
        except Exception:
            bad.append(line)
    if bad:
        broker.produce_raw(DLQ, *bad)
        wh.dq(batch_id, key, "DLQ", None, "FAIL", f"{len(bad)} unparseable messages → {DLQ}")
        wh.alert(key, "WARN", f"{len(bad)} message(s) sent to dead-letter topic {DLQ}")
    try:
        frame = pd.DataFrame(rows)
        data_cols = [c for c in frame.columns if not c.startswith("_")]
        if rows:
            frame[data_cols] = frame[data_cols].astype(object).where(frame[data_cols].notna(), None)
        added = [c for c in data_cols if c not in wh.columns(*raw.split("."))]
        expected = [e["column_name"] for e in wh.expected(key)]
        with wh.wh() as c:
            for col in added:  # schema evolution, as the Snowflake sink does with ENABLE_SCHEMA_EVOLUTION
                c.execute(f"ALTER TABLE {raw} ADD COLUMN {col} VARCHAR")
        drift = [col for col in added if col not in expected]
        if drift:
            if reg["schema_policy"] == "ADD_COLUMNS":
                with wh.wh() as c:
                    for i, col in enumerate(drift, len(expected) + 1):
                        c.execute("INSERT INTO ctl.expected_schema VALUES (?,?,'VARCHAR',TRUE,FALSE,?,'AUTO_ADDED')",
                                  [key, col, i])
                wh.alert(key, "INFO", f"Source added {drift}; RAW evolved and expected schema updated")
            else:
                wh.dq(batch_id, key, "SCHEMA_DRIFT", ",".join(drift), "FAIL", "STRICT: held back from curated")
                wh.alert(key, "WARN", f"Schema drift {drift}: RAW evolved, promotion to curated blocked (STRICT)")
        if rows:
            with wh.wh() as c:
                c.register("_evt", frame)
                c.execute(f"INSERT INTO {raw} BY NAME SELECT *, current_timestamp AS _ingest_ts, "
                          f"? AS _batch_id FROM _evt", [batch_id])
                c.unregister("_evt")
        last = msgs[-1][0] + 1
        wh.run("INSERT OR REPLACE INTO ctl.kafka_offsets VALUES (?, ?)", [topic, last])
        ops = frame["_op_type"].value_counts().to_dict() if rows else {}
        wh.update_run(batch_id, "SUCCESS" if not bad else "SUCCESS_WITH_DLQ", end=True, loaded_rows=len(rows),
                      inserted=ops.get("I", 0) + ops.get("R", 0), updated=ops.get("U", 0), deleted=ops.get("D", 0))
        wh.run("UPDATE ctl.watermark SET last_hwm=current_timestamp, last_batch_id=?, updated_at=current_timestamp "
               "WHERE object_key=?", [batch_id, key])
        return "SUCCESS" if not bad else "SUCCESS_WITH_DLQ"
    except Exception as e:
        return _fail(batch_id, key, "FAILED", str(e)[:500])


def current_state_count(key, pk):
    reg = wh.registry(key)
    return wh.one(f"SELECT COUNT(*) FROM (SELECT _op_type FROM {reg['raw_table']} QUALIFY ROW_NUMBER() OVER "
                  f"(PARTITION BY {pk} ORDER BY _lsn DESC) = 1) WHERE _op_type <> 'D'")[0]
