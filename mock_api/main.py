"""Mock FINEOS async API + Workday RaaS endpoint for the onboarding demo."""
import csv
import io
import time
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from data import FINEOS, FINEOS_STORES, WORKDAY, WORKDAY_STORES

app = FastAPI(title="Mock FINEOS + Workday")
JOBS = {}


@app.get("/fineos/catalog")
def fineos_catalog():
    return [{"object": k, "description": v["description"], "api_available": v["available"],
             "api_url": f"/edapi/async/{k.lower()}" if v["available"] else None,
             "watermark_param": "lastUpdatedFrom", "primary_key_hint": v["pk"]} for k, v in FINEOS.items()]


class JobRequest(BaseModel):
    object: str
    last_updated_from: str = "1900-01-01 00:00:00"
    scenario: str = "normal"
    preview: bool = False


@app.post("/fineos/jobs")
def submit_job(req: JobRequest):
    store = FINEOS_STORES.get(req.object)
    if not store:
        raise HTTPException(404, f"No async API for {req.object}")
    if not req.preview:
        store.activity()
    rows = [r for r in store.rows.values() if r["LAST_UPDATED"] > req.last_updated_from]
    rows = sorted(rows, key=lambda r: r["LAST_UPDATED"])[:100] if req.preview else rows
    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = dict(ready_at=time.time() + (0.3 if req.preview else 1.5),
                        csv=_to_csv(_apply_scenario(rows, req.scenario, FINEOS[req.object]["pk"]),
                                      list(next(iter(store.rows.values())))))
    return {"job_id": job_id, "status": "SUBMITTED"}


@app.get("/fineos/jobs/{job_id}")
def job_status(job_id: str):
    job = JOBS.get(job_id) or _404()
    return {"job_id": job_id, "status": "COMPLETED" if time.time() >= job["ready_at"] else "RUNNING"}


@app.get("/fineos/jobs/{job_id}/download", response_class=PlainTextResponse)
def job_download(job_id: str):
    job = JOBS.get(job_id) or _404()
    if time.time() < job["ready_at"]:
        raise HTTPException(409, "Job still running")
    return job["csv"]


@app.get("/workday/reports")
def workday_reports():
    return [{"report": k, "description": v["description"], "primary_key_hint": v["pk"],
             "report_url": f"/ccx/service/customreport2/unum/INT_{k}?format=json"} for k, v in WORKDAY.items()]


@app.get("/workday/raas/{report}")
def workday_raas(report: str, scenario: str = "normal", preview: bool = False):
    store = WORKDAY_STORES.get(report) or _404()
    if not preview:
        store.activity(inserts=1, updates=3, deletes=1, stamp=False)
    rows = [dict(r) for r in store.rows.values()]
    if scenario == "empty":
        rows = []
    elif scenario == "partial":
        rows = rows[: len(rows) // 2]
    else:
        rows = _apply_scenario(rows, scenario, WORKDAY[report]["pk"])
    return {"Report_Entry": rows}


class NewColumn(BaseModel):
    name: str


@app.get("/admin/{system}/{obj}/columns")
def source_columns(system: str, obj: str):
    store = (FINEOS_STORES if system == "fineos" else WORKDAY_STORES).get(obj) or _404()
    return list(next(iter(store.rows.values())))


@app.post("/admin/{system}/{obj}/columns")
def add_source_column(system: str, obj: str, col: NewColumn):
    """Demo hook: the source team adds a column (persists for all later extracts)."""
    store = (FINEOS_STORES if system == "fineos" else WORKDAY_STORES).get(obj) or _404()
    store.add_column(col.name.upper())
    return {"object": obj, "columns": list(next(iter(store.rows.values())))}


def _apply_scenario(rows, scenario, pk):
    rows = [dict(r) for r in rows]
    if not rows:
        return rows
    cols = list(rows[0])
    if scenario == "reorder":
        rows = [{c: r[c] for c in reversed(cols)} for r in rows]
    elif scenario == "missing_column":
        drop = next(c for c in reversed(cols) if c not in (pk, "LAST_UPDATED"))
        for r in rows:
            r.pop(drop)
    elif scenario == "new_column":
        for r in rows:
            r["SOURCE_CHANNEL"] = "PORTAL"
    elif scenario == "dup_pk":
        rows.append(dict(rows[0]))
    elif scenario == "bad_type":
        target = next((c for c in cols if any(x in c for x in ("AMOUNT", "DATE"))), None)
        if target:
            rows[0][target] = "N/A"
    return rows


def _to_csv(rows, default_cols):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]) if rows else default_cols, quoting=csv.QUOTE_MINIMAL)
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def _404():
    raise HTTPException(404, "Not found")
