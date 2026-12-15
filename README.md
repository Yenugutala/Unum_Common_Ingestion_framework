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

## Demo script — two personas

Switch persona with the **Requester / Approver** control at the top of the sidebar.

### Flow 1 — Onboard a new object
| # | Persona | Screen | Action |
|---|---|---|---|
| 1 | Requester | New onboarding request | Source **FINEOS** → pick `CLAIM` from the API catalog → *Fetch sample & detect schema* |
| 2 | Requester | 〃 | Review the types and PK → *Approve schema* |
| 3 | Requester | 〃 | Set frequency and start time (the upcoming runs show) → target schema: keep `raw`, or *Create new schema* → *Submit for approval* |
| 4 | Requester | Confirmation | *Switch to Approver → review* |
| 5 | Approver | Approval queue | Open the **Code changes (PR preview)** tab → *Approve as Data Governance* (plus *Platform Architecture* for a new schema) |
| 6 | Approver | 〃 | Banner: "code changes generated and PR raised" → *Review pull request* |
| 7 | Approver | Pull requests | Files, diff (YAML, DDL, Control-M job, schema script) → *Approve & merge PR* → deployment steps + first load |

### Flow 2 — Schema change (add columns)
| # | Persona | Screen | Action |
|---|---|---|---|
| 1 | Requester | Schema change request | Pick the live object → *Add column in source system* (the demo source team adds `SOURCE_CHANNEL`) |
| 2 | Approver (optional) | Operations | *Run now* → **Schema failed** under STRICT; the batch is quarantined and the watermark doesn't move |
| 3 | Requester | Schema change request | *Compare source with live schema* → new column detected → confirm type → *Submit schema change* |
| 4 | Approver | Approval queue → Pull requests | Approve → PR contains the YAML (v2 + change history), regenerated DDL, `..._V002__add_columns.sql` migration and the Control-M update → merge |
| 5 | — | Deployment | Migration applied, expected schema now v2, next load succeeds with the new column |

Navalink and Workday follow the same two flows. For Navalink, the PR also carries the Debezium, sink and topic configs.
**Operations** has the pre-approval rules toggle (off by default, so every request reaches the queue), failure
simulation, the run log, data-quality results, alerts, quarantine and replay, the Control-M definitions and a data browser.

### Branding
Drop the logo files at `portal/assets/unum.png` and `portal/assets/sigmoid.png` (jpg, svg and webp also work).
Until then, text wordmarks are shown.

### Real GitHub PRs
1. Create an **empty** GitHub repo, e.g. `ingestion-config` (default branch `main`).
2. Create a fine-grained token for that repo only, with **Contents: Read and write** and **Pull requests: Read and write**.
3. In `.env`: `PR_MODE=github`, `GITHUB_REPO=<owner>/ingestion-config`, `GITHUB_TOKEN=<token>`.
4. `./run.sh --reset`

Each approval then pushes a branch and opens a real PR. The portal shows *Open PR on GitHub* links on the Approval
queue, Pull requests and Tracker screens. *Merge on GitHub & deploy* merges through the GitHub API. If a reviewer
already merged the PR on github.com, the same button just deploys. Publishing always reads from `origin/main`.
Note: the token is stored in `runtime/config-repo/.git/config` as part of the remote URL (gitignored, local only).

### Control-M
Every PR includes `controlm/<source>_ingestion.json` (Control-M Automation API jobs-as-code, one folder per source).
On merge it is deployed: really, when `CTM_ENDPOINT` and `CTM_TOKEN` are set in `.env`, otherwise simulated.

## Layout

```
mock_api/        fake FINEOS async API + Workday RaaS
mock_sources/    fake Navalink SQL Server + CDC simulator
core/            workflow, rules, repo (PRs), controlm, scheduler, loaders, warehouse, adapters/<source>.py
templates/       DDL template
portal/          Streamlit UI: app.py (role-based navigation), views/, ui.py (enterprise theme), assets/ (logos)
runtime/         generated at run time (gitignored): databases, landing/quarantine, topics, config repo
```
