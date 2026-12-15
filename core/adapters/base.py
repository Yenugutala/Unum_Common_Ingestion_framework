"""Shared adapter behaviour: config-as-code generation and registration from main."""
import json

import yaml
from jinja2 import Environment, FileSystemLoader

from .. import repo, warehouse as wh
from ..config import TEMPLATES

_env = Environment(loader=FileSystemLoader(TEMPLATES), trim_blocks=True, lstrip_blocks=True)


class Adapter:
    source = pattern = label = ""
    load_types = ["INCREMENTAL"]
    scenarios = ["normal"]

    def key(self, obj):
        return f"{self.source}_{obj}".lower()

    def config_path(self, obj):
        return f"config/{self.source.lower()}/{obj.lower()}.yml"

    def ddl_path(self, obj):
        return f"sql/{self.source.lower()}/{obj.lower()}.sql"

    # -- per-source hooks -------------------------------------------------
    def discover(self): raise NotImplementedError
    def sample(self, obj): raise NotImplementedError
    def propose_schema(self, obj, df, meta): raise NotImplementedError
    def schedule_options(self): raise NotImplementedError
    def run(self, key): raise NotImplementedError
    def extra_config(self, req): return {}
    def extra_files(self, req, cfg): return {}
    def on_publish(self, cfg): return []

    # -- shared -----------------------------------------------------------
    def onboarded(self):
        return set(wh.df("SELECT object_name FROM ctl.source_registry WHERE source_system=? AND active",
                         [self.source])["object_name"])

    def config_doc(self, req):
        s, m = req["schedule_json"], req["meta"]
        return {
            "source_system": self.source, "object_name": req["object"], "pattern": self.pattern,
            "request_id": req["id"], "requested_by": req["requester"], "owner": m.get("owner"),
            "classification": m.get("classification"),
            "schedule": {"frequency": s["frequency"], "trigger": s["trigger"]},
            "load": {"type": s["load_type"], "primary_keys": [c["column_name"] for c in req["schema_json"] if c["is_pk"]],
                     "watermark_column": s.get("watermark_column"), "lookback_minutes": s.get("lookback_minutes", 0),
                     "volume_drop_pct": s.get("volume_drop_pct")},
            "schema_policy": s["schema_policy"],
            **self.extra_config(req),
            "columns": [{"name": c["column_name"], "type": c["data_type"], "nullable": bool(c["is_nullable"]),
                         "pk": bool(c["is_pk"])} for c in req["schema_json"]],
        }

    def files(self, req):
        cfg = self.config_doc(req)
        ddl = _env.get_template("ddl.sql.j2").render(
            request_id=req["id"], source=self.source, object=req["object"], pattern=self.pattern,
            key=self.key(req["object"]),
            cols="\n".join(f"  {c['column_name']} VARCHAR," for c in req["schema_json"]))
        return {self.config_path(req["object"]): yaml.safe_dump(cfg, sort_keys=False),
                self.ddl_path(req["object"]): ddl, **self.extra_files(req, cfg)}

    def publish(self, req):
        """Deploy strictly from what is merged on main."""
        obj = req["object"]
        cfg = yaml.safe_load(repo.read_main(self.config_path(obj)))
        ddl = repo.read_main(self.ddl_path(obj))
        key, load = self.key(obj), cfg["load"]
        with wh.wh() as c:
            c.execute(ddl)
            c.execute("DELETE FROM ctl.source_registry WHERE object_key=?", [key])
            c.execute("INSERT INTO ctl.source_registry VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,TRUE,current_timestamp)",
                      [key, self.source, obj, self.pattern, load["type"], ",".join(load["primary_keys"]),
                       load.get("watermark_column"), load.get("lookback_minutes") or 0,
                       f"stg.{key}" if self.pattern == "BATCH_CSV" else None, f"raw.{key}", cfg["schema_policy"],
                       load.get("volume_drop_pct"), json.dumps(cfg["schedule"]), json.dumps({k: v for k, v in cfg.items() if k != "columns"})])
            c.execute("DELETE FROM ctl.expected_schema WHERE object_key=?", [key])
            c.executemany("INSERT INTO ctl.expected_schema VALUES (?,?,?,?,?,?,'CONFIG')",
                          [[key, col["name"], col["type"], col["nullable"], col["pk"], i]
                           for i, col in enumerate(cfg["columns"], 1)])
            c.execute("INSERT INTO ctl.watermark SELECT ?, TIMESTAMP '1900-01-01', NULL, current_timestamp "
                      "WHERE NOT EXISTS (SELECT 1 FROM ctl.watermark WHERE object_key=?)", [key, key])
        steps = [f"Executed {self.ddl_path(obj)} from main", f"Registered {key} in ctl.source_registry",
                 f"Loaded {len(cfg['columns'])} columns into ctl.expected_schema"]
        return steps + self.on_publish(cfg)
