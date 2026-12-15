# Common Ingestion Framework — Onboarding Portal (demo)

A self-service portal that replaces the chain of manual handoffs used to onboard data from **FINEOS** (async API → CSV),
**Navalink** (SQL Server → Debezium → Kafka) and **Workday** (RaaS → OpenFlow). One request form, approvals in
parallel, a generated pull request, and publishing from `main`. The same control tables, checks and run log are
used for every source.

## Run it

```bash
./run.sh            # first run creates .venv and installs requirements (needs python3.11)
./run.sh --reset    # wipe all demo state and start fresh
```

Open http://localhost:8501. The mock source API runs on http://localhost:8000/docs.

## What stands in for what

| Production | Demo |
|---|---|
| FINEOS async API | `mock_api/` FastAPI app: submit → poll → download CSV, plus fault injection |
| Workday RaaS | `mock_api/` `/workday/raas/{report}` JSON endpoint |
| Navalink SQL Server + Debezium | `mock_sources/navalink.py`: SQLite database + CDC event simulator |
| Confluent Kafka | `core/broker.py`: one JSONL file per topic |
| Snowflake | DuckDB (`runtime/warehouse.duckdb`) with `ctl`, `stg`, `raw` and `ofl` schemas |
| Git repo + PR | `runtime/config-repo` (local mode), or a real GitHub PR (`PR_MODE=github` in `.env`) |
| Control-M | APScheduler running inside the portal |

## Demo script (about 10 minutes)

1. **New Request** → FINEOS → pick `CLAIM` → *Fetch sample & detect schema* → review the types and primary key →
   *Approve schema* → choose *Every 2 minutes (demo)* and note the upcoming runs → classification **Confidential** →
   *Submit*.
2. **Approvals** → act as *Data Governance* → open "Files that will be raised in the PR" → *Approve*.
3. **Pull Requests** → review the diff (YAML + DDL) → *Approve & merge PR*. Publishing creates the tables, registers
   the object, schedules it and runs the first load.
4. **Ops** → *Set & run now* with `reorder` (passes, because columns match by name), then `missing_column` (fails and
   the batch is quarantined). Look at the *Data quality* and *Alerts* tabs. Switch the policy, then replay from
   *Quarantine*. Try `crash_after_upload`, then use the *Run sweeper* button.
5. **Navalink** → request `POLICY` (Internal): it's auto-approved by rule NAV-01 and goes straight to a PR. The PR
   contains the generated Debezium, sink and topic configs. Merge it, then in **Ops** generate changes, add a source
   column (schema evolution) and send a corrupt message (DLQ). Watch consumer lag and reconciliation.
6. Request `TXN_AUDIT`: 15k rows in the `audit` schema, so it's routed to the **Principal Engineer** (rule NAV-02).
7. **Workday** → `WORKER` → merge, then in **Ops** run `empty` and `partial` (the guards block them, RAW stays
   intact) and `normal` (only the I/U/D change rows are written).
8. **Tracker** → the full timeline of each request, from request to live.

Set `MAX_TOPICS_PER_CONNECTOR=2` in `.env` to watch the sink connector split into a second connector.

## Layout

```
mock_api/        fake FINEOS async API + Workday RaaS
mock_sources/    fake Navalink SQL Server + CDC simulator
core/            workflow, rules, repo (PRs), scheduler, loaders, warehouse, adapters/<source>.py
templates/       DDL template
portal/          Streamlit UI (Home + pages)
runtime/         generated at run time (gitignored): databases, landing/quarantine, topics, config repo
```
