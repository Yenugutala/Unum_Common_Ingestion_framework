import csv
import datetime as dt
import io
import time

import pandas as pd
import requests

from .base import Adapter
from .. import loaders, state, warehouse as wh
from ..config import LANDING, MOCK_API
from ..schema import infer


def _extract(obj, last_updated_from, scenario="normal", preview=False):
    """Async API contract: submit job → poll status → download CSV."""
    job = requests.post(f"{MOCK_API}/fineos/jobs", timeout=10, json=dict(
        object=obj, last_updated_from=last_updated_from, scenario=scenario, preview=preview)).json()
    for _ in range(60):
        if requests.get(f"{MOCK_API}/fineos/jobs/{job['job_id']}", timeout=10).json()["status"] == "COMPLETED":
            break
        time.sleep(0.5)
    else:
        raise TimeoutError(f"Async job {job['job_id']} did not complete")
    return requests.get(f"{MOCK_API}/fineos/jobs/{job['job_id']}/download", timeout=30).text


class FineosAdapter(Adapter):
    source, pattern, label = "FINEOS", "BATCH_CSV", "FINEOS · Async API → CSV → batch"
    load_types = ["INCREMENTAL", "FULL"]
    scenarios = ["normal", "reorder", "missing_column", "new_column", "dup_pk", "bad_type", "crash_after_upload"]

    def discover(self):
        live = self.onboarded()
        return [{"name": c["object"], "description": c["description"], "available": c["api_available"],
                 "api_url": c["api_url"], "pk_hint": c["primary_key_hint"], "onboarded": c["object"] in live}
                for c in requests.get(f"{MOCK_API}/fineos/catalog", timeout=10).json()]

    def sample(self, obj):
        text = _extract(obj, "1900-01-01 00:00:00", preview=True)
        df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)
        item = next(c for c in self.discover() if c["name"] == obj)
        return df, {"api_url": item["api_url"], "description": item["description"], "pk_hint": item["pk_hint"],
                    "watermark_param": "lastUpdatedFrom"}

    def propose_schema(self, obj, df, meta):
        return infer(df, meta.get("pk_hint"))

    def schedule_options(self):
        return ["Every 2 minutes (demo)", "Hourly", "Every 6 hours", "Daily"]

    def extra_config(self, req):
        return {"api": {"url": req["meta"]["api_url"], "watermark_param": req["meta"]["watermark_param"]}}

    def on_publish(self, cfg):
        return [f"Java extractor will pick up {cfg['object_name']} from ctl.source_registry on its next cycle"]

    def add_source_column(self, obj, name):
        requests.post(f"{MOCK_API}/admin/fineos/{obj}/columns", json={"name": name}, timeout=10).raise_for_status()

    def run(self, key):
        reg = wh.registry(key)
        if loaders.busy(key):
            return "SKIPPED (batch already in progress)"
        obj = reg["object_name"]
        hwm = wh.one("SELECT last_hwm FROM ctl.watermark WHERE object_key=?", [key])[0]
        full = reg["load_type"] == "FULL"
        window_from = dt.datetime(1900, 1, 1) if full else hwm - dt.timedelta(minutes=int(reg["lookback_minutes"]))
        window_to = dt.datetime.now()
        batch_id = f"{obj}_{window_to:%Y%m%d%H%M%S%f}"
        scenario = state.pop_scenario(key)
        wh.log_run(batch_id, key, "STARTED", window_from=window_from, window_to=window_to)
        try:
            text = _extract(obj, window_from.strftime("%Y-%m-%d %H:%M:%S"), scenario)
        except Exception as e:
            wh.update_run(batch_id, "FAILED", end=True, error_message=f"Extract failed: {e}"[:500])
            wh.alert(key, "ERROR", f"{batch_id}: extract failed — {e}")
            return "FAILED"
        folder = LANDING / "fineos" / obj.lower() / batch_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "part-0001.csv").write_text(text)
        source_rows = max(sum(1 for _ in csv.reader(io.StringIO(text))) - 1, 0)
        wh.update_run(batch_id, "EXTRACTED", file_path=str(folder), source_rows=source_rows)
        if scenario == "crash_after_upload":
            return "CRASHED after upload — batch left EXTRACTED for the sweeper"
        return loaders.load_batch(batch_id)
