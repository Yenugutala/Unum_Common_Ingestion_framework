"""Fake Navalink SQL Server (SQLite) + a Debezium-style CDC simulator that writes to the topic queue."""
import datetime as dt
import random
import sqlite3

from core.config import NAVALINK_DB
from core import broker

R = random.Random()
TOPIC_PREFIX = "prodv1.natalink.p"

TABLES = {
    ("dbo", "POLICY"): ("POLICY_ID INTEGER PRIMARY KEY, POLICY_NUMBER TEXT, PRODUCT TEXT, PREMIUM DECIMAL(18,2), "
                        "STATUS TEXT, EFFECTIVE_DATE DATE, UPDATED_AT TIMESTAMP", 200),
    ("dbo", "PAYMENT"): ("PAYMENT_ID INTEGER PRIMARY KEY, POLICY_ID INTEGER, AMOUNT DECIMAL(18,2), "
                         "PAID_DATE DATE, CHANNEL TEXT, UPDATED_AT TIMESTAMP", 400),
    ("dbo", "CLAIMANT"): ("CLAIMANT_ID INTEGER PRIMARY KEY, FULL_NAME TEXT, STATE TEXT, BIRTH_DATE DATE, "
                          "UPDATED_AT TIMESTAMP", 150),
    ("audit", "TXN_AUDIT"): ("AUDIT_ID INTEGER PRIMARY KEY, POLICY_ID INTEGER, ACTION TEXT, ACTOR TEXT, "
                             "EVENT_TS TIMESTAMP", 15000),
}


def topic_for(schema, table):
    return f"{TOPIC_PREFIX}.{schema}.{table}".lower()


def _con():
    return sqlite3.connect(NAVALINK_DB, check_same_thread=False)


def _value(col, ctype, i):
    c, t = col.upper(), ctype.upper()
    if c.endswith("_ID") and "PRIMARY" not in t:
        return R.randint(1, 200)
    if "DECIMAL" in t:
        return round(R.uniform(20, 5000), 2)
    if t.startswith("DATE"):
        return (dt.date(2020, 1, 1) + dt.timedelta(days=R.randint(0, 2000))).isoformat()
    if t.startswith("TIMESTAMP"):
        return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    options = {"PRODUCT": ["STD", "LTD", "LIFE", "DENTAL"], "STATUS": ["ACTIVE", "LAPSED", "PENDING"],
               "CHANNEL": ["ACH", "CARD", "CHECK"], "STATE": ["ME", "TN", "SC", "NY"],
               "ACTION": ["CREATE", "UPDATE", "VIEW"], "ACTOR": ["svc_batch", "agent01", "agent07"]}
    if c in options:
        return R.choice(options[c])
    if c == "POLICY_NUMBER":
        return f"PN-{i:07d}"
    return f"{c.title()} {i}"


def columns(table):
    with _con() as c:
        return [(r[1], r[2], bool(r[5])) for r in c.execute(f"PRAGMA table_info({table})")]


def _row(table, i):
    return {n: (i if pk else _value(n, t, i)) for n, t, pk in columns(table)}


def seed(force=False):
    with _con() as c:
        if not force and c.execute("SELECT name FROM sqlite_master WHERE name='_tables'").fetchone():
            return
        c.execute("DROP TABLE IF EXISTS _tables")
        c.execute("CREATE TABLE _tables(schema_name TEXT, table_name TEXT, cdc_enabled INTEGER DEFAULT 0)")
        c.execute("CREATE TABLE IF NOT EXISTS _lsn(v INTEGER)")
        c.execute("DELETE FROM _lsn")
        c.execute("INSERT INTO _lsn VALUES (1000)")
        for (schema, table), (ddl, n) in TABLES.items():
            c.execute(f"DROP TABLE IF EXISTS {table}")
            c.execute(f"CREATE TABLE {table} ({ddl})")
            c.execute("INSERT INTO _tables(schema_name, table_name) VALUES (?, ?)", (schema, table))
        c.commit()
    for (_, table), (_, n) in TABLES.items():
        rows = [_row(table, i) for i in range(1, n + 1)]
        with _con() as c:
            cols = list(rows[0])
            c.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                          [tuple(r.values()) for r in rows])


def list_tables():
    with _con() as c:
        out = []
        for schema, table, cdc in c.execute("SELECT schema_name, table_name, cdc_enabled FROM _tables"):
            n = c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            out.append({"schema": schema, "table": table, "row_count": n, "cdc_enabled": bool(cdc)})
        return out


def schema_of(table):
    with _con() as c:
        return c.execute("SELECT schema_name FROM _tables WHERE table_name=?", (table,)).fetchone()[0]


def sample(table, n=100):
    import pandas as pd
    with _con() as c:
        return pd.read_sql(f"SELECT * FROM {table} LIMIT {n}", c).astype(str)


def row_count(table):
    with _con() as c:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _next_lsn(c):
    c.execute("UPDATE _lsn SET v = v + 1")
    return c.execute("SELECT v FROM _lsn").fetchone()[0]


def _event(c, table, op, before, after):
    """Debezium envelope; decimals/dates/timestamps converted to strings like the real connector config."""
    s = lambda r: None if r is None else {k: (None if v is None else str(v)) for k, v in r.items()}
    return {"payload": {"before": s(before), "after": s(after), "op": op,
                        "source": {"connector": "sqlserver", "db": "NAVALINK", "schema": schema_of(table),
                                   "table": table, "change_lsn": _next_lsn(c)},
                        "ts_ms": int(dt.datetime.now().timestamp() * 1000)}}


def enable_cdc(table):
    """DBA step: enable CDC, then Debezium takes an initial snapshot (op='r')."""
    with _con() as c:
        c.row_factory = sqlite3.Row
        c.execute("UPDATE _tables SET cdc_enabled=1 WHERE table_name=?", (table,))
        rows = [dict(r) for r in c.execute(f"SELECT * FROM {table}")]
        events = [_event(c, table, "r", None, r) for r in rows]
        c.commit()
    broker.produce(topic_for(schema_of(table), table), events)
    return len(events)


def generate_changes(table, n=10):
    """Random inserts / updates / deletes applied to the source and emitted as CDC events."""
    counts = {"c": 0, "u": 0, "d": 0}
    events = []
    with _con() as c:
        c.row_factory = sqlite3.Row
        pk = next(name for name, _, is_pk in columns(table) if is_pk)
        for _ in range(n):
            op = R.choices(["u", "c", "d"], weights=[6, 3, 1])[0]
            if op == "c":
                new_id = c.execute(f"SELECT COALESCE(MAX({pk}),0)+1 FROM {table}").fetchone()[0]
                row = _row(table, new_id)
                c.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                          tuple(row.values()))
                events.append(_event(c, table, "c", None, row))
            else:
                hit = c.execute(f"SELECT * FROM {table} ORDER BY RANDOM() LIMIT 1").fetchone()
                if not hit:
                    continue
                before = dict(hit)
                if op == "u":
                    after = {**before, **{k: v for k, v in _row(table, before[pk]).items() if k != pk}}
                    sets = ",".join(f"{k}=?" for k in after if k != pk)
                    c.execute(f"UPDATE {table} SET {sets} WHERE {pk}=?",
                              tuple(v for k, v in after.items() if k != pk) + (before[pk],))
                    events.append(_event(c, table, "u", before, after))
                else:
                    c.execute(f"DELETE FROM {table} WHERE {pk}=?", (before[pk],))
                    events.append(_event(c, table, "d", before, None))
            counts[op] += 1
        c.commit()
    broker.produce(topic_for(schema_of(table), table), events)
    return counts


def add_column(table, column="RISK_SCORE"):
    """Source schema change: new column appears in subsequent CDC events."""
    with _con() as c:
        if column not in [x[0] for x in columns(table)]:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
            c.commit()
    return column


def send_poison(table):
    broker.produce_raw(topic_for(schema_of(table), table), "{not-valid-json: <<corrupt>>")
