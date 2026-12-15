import datetime as dt
import json

import pandas as pd
import requests

from .base import Adapter
from .. import loaders, state, warehouse as wh
from ..config import MOCK_API
from ..schema import infer


class WorkdayAdapter(Adapter):
    source, pattern, label = "WORKDAY", "SNAPSHOT_CONNECTOR", "Workday · RaaS → OpenFlow (OFL) → RAW"
    load_types = ["SNAPSHOT"]
    scenarios = ["normal", "empty", "partial", "new_column", "missing_column", "dup_pk"]

    def _reports(self):
        return requests.get(f"{MOCK_API}/workday/reports", timeout=10).json()

    def discover(self):
        live = self.onboarded()
        return [{"name": r["report"], "description": r["description"], "report_url": r["report_url"],
                 "pk_hint": r["primary_key_hint"], "available": True, "onboarded": r["report"] in live}
                for r in self._reports()]

    def _fetch(self, obj, scenario="normal", preview=False):
        r = requests.get(f"{MOCK_API}/workday/raas/{obj}", params={"scenario": scenario, "preview": preview}, timeout=20)
        r.raise_for_status()
        return r.json()["Report_Entry"]

    def sample(self, obj):
        item = next(r for r in self.discover() if r["name"] == obj)
        df = pd.DataFrame(self._fetch(obj, preview=True)).astype(str)
        return df, {"report": obj, "report_url": item["report_url"], "description": item["description"],
                    "pk_hint": item["pk_hint"]}

    def propose_schema(self, obj, df, meta):
        return infer(df, meta.get("pk_hint"))

    def schedule_options(self):
        return ["Every 2 minutes (demo)", "Daily", "Every 6 hours"]

    def extra_config(self, req):
        return {"workday": {"report_url": req["meta"]["report_url"], "format": "json"},
                "openflow": {"parameter_context": f"Workday Ingestion - {req['object']}",
                             "ofl_table": f"OFL.WORKDAY.{req['object']}"}}

    def extra_files(self, req, cfg):
        params = {"name": cfg["openflow"]["parameter_context"],
                  "inherits": ["Workday Source Parameters", "Snowflake Destination Parameters"],
                  "parameters": {"Report URL": cfg["workday"]["report_url"], "Report Format": "JSON",
                                 "Destination Database": "OFL", "Destination Schema": "WORKDAY",
                                 "Destination Table": req["object"], "Ingestion Mode": "TRUNCATE_RELOAD"}}
        return {f"openflow/workday_{req['object'].lower()}_params.json": json.dumps(params, indent=2)}

    def on_publish(self, cfg):
        return [f"OpenFlow parameter context '{cfg['openflow']['parameter_context']}' deployed by service account",
                f"OFL → RAW standard copy registered for {cfg['object_name']}"]

    def add_source_column(self, obj, name):
        requests.post(f"{MOCK_API}/admin/workday/{obj}/columns", json={"name": name}, timeout=10).raise_for_status()

    def run(self, key):
        reg = wh.registry(key)
        if loaders.busy(key):
            return "SKIPPED (batch already in progress)"
        scenario = state.pop_scenario(key)
        batch_id = f"{reg['object_name']}_{dt.datetime.now():%Y%m%d%H%M%S%f}"
        wh.log_run(batch_id, key, "STARTED", window_to=dt.datetime.now())
        try:
            entries = self._fetch(reg["object_name"], scenario)
        except Exception as e:
            wh.update_run(batch_id, "FAILED", end=True, error_message=f"RaaS call failed: {e}"[:500])
            return "FAILED"
        return loaders.load_snapshot(batch_id, key, entries)
