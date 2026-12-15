"""Shared adapter behaviour: config-as-code generation and deployment from main."""
import json

import yaml
from jinja2 import Environment, FileSystemLoader

from .. import controlm, repo, warehouse as wh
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

    def migration_path(self, obj, version):
        return f"sql/{self.source.lower()}/migrations/{obj.lower()}_V{version:03d}__add_columns.sql"

    @staticmethod
    def schema_path(name):
        return f"sql/schemas/{name}.sql"

    # -- per-source hooks -------------------------------------------------
    def discover(self): raise NotImplementedError
    def sample(self, obj): raise NotImplementedError
    def propose_schema(self, obj, df, meta): raise NotImplementedError
    def schedule_options(self): raise NotImplementedError
    def run(self, key): raise NotImplementedError
    def add_source_column(self, obj, name): raise NotImplementedError
    def extra_config(self, req): return {}
    def extra_files(self, req, cfg): return {}
    def on_publish(self, cfg): return []

    # -- shared -----------------------------------------------------------
    def onboarded(self):
        return set(wh.df("SELECT object_name FROM ctl.source_registry WHERE source_system=? AND active",
                         [self.source])["object_name"])

    def live_config(self, obj):
        text = repo.read_main(self.config_path(obj))
        return yaml.safe_load(text) if text else None

    def target_tables(self, cfg):
        key = self.key(cfg["object_name"])
        return ([f"stg.{key}"] if self.pattern == "BATCH_CSV" else []) + [f"{cfg['target_schema']}.{key}"]

    def _ddl(self, rid, obj, target, version, columns):
        return _env.get_template("ddl.sql.j2").render(
            request_id=rid, source=self.source, object=obj, pattern=self.pattern, key=self.key(obj),
            raw_schema=target, version=version,
            cols="\n".join(f"  {c['column_name']} VARCHAR," for c in columns))

    def config_doc(self, req):
        s, m = req["schedule_json"], req["meta"]
        return {
            "source_system": self.source, "object_name": req["object"], "pattern": self.pattern,
            "request_id": req["id"], "requested_by": req["requester"], "owner": m.get("owner"),
            "classification": m.get("classification"), "target_schema": m.get("target_schema", "raw"),
            "schema_version": 1,
            "schedule": {"frequency": s["frequency"], "trigger": s["trigger"]},
            "load": {"type": s["load_type"], "primary_keys": [c["column_name"] for c in req["schema_json"] if c["is_pk"]],
                     "watermark_column": s.get("watermark_column"), "lookback_minutes": s.get("lookback_minutes", 0),
                     "volume_drop_pct": s.get("volume_drop_pct")},
            "schema_policy": s["schema_policy"],
            **self.extra_config(req),
            "columns": [{"name": c["column_name"], "type": c["data_type"], "nullable": bool(c["is_nullable"]),
                         "pk": bool(c["is_pk"])} for c in req["schema_json"]],
        }

    def _controlm_files(self, cfg):
        docs = [yaml.safe_load(repo.read_main(p)) for p in repo.list_main(f"config/{self.source.lower()}/")
                if p.endswith(".yml")]
        docs = [d for d in docs if d["object_name"] != cfg["object_name"]] + [cfg]
        return {controlm.folder_path(self.source): controlm.folder(self.source, docs)}

    def _deploy_controlm(self):
        text = repo.read_main(controlm.folder_path(self.source))
        return [f"Control-M folder UNUM_INGEST_{self.source}: {controlm.deploy(text)}"] if text else []

    def files(self, req):
        if req.get("request_type") == "SCHEMA_CHANGE":
            return self.change_files(req)
        cfg = self.config_doc(req)
        out = {self.config_path(req["object"]): yaml.safe_dump(cfg, sort_keys=False),
               self.ddl_path(req["object"]): self._ddl(req["id"], req["object"], cfg["target_schema"], 1,
                                                       req["schema_json"])}
        if req["meta"].get("new_schema"):
            out[self.schema_path(cfg["target_schema"])] = (
                f"-- New schema requested in #{req['id']} by {req['requester']}; approved by Architecture + Governance\n"
                f"CREATE SCHEMA IF NOT EXISTS {cfg['target_schema']};\n")
        return {**out, **self.extra_files(req, cfg), **self._controlm_files(cfg)}

    def change_files(self, req):
        """Additive schema change: bump version, append columns, add a migration, regenerate the base DDL."""
        obj, new = req["object"], req["meta"]["new_columns"]
        cfg = self.live_config(obj)
        version = cfg.get("schema_version", 1) + 1
        cfg["schema_version"] = version
        cfg["columns"] += [{"name": c["column_name"], "type": c["data_type"], "nullable": True, "pk": False}
                           for c in new]
        cfg.setdefault("change_history", []).append(
            {"version": version, "request_id": req["id"], "requested_by": req["requester"],
             "added_columns": [c["column_name"] for c in new], "reason": req["meta"].get("reason", "")})
        mig = "\n".join([f"-- Schema v{version} for {self.source}.{obj} · request #{req['id']} · additive only"] +
                        [f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS {c['column_name']} VARCHAR;"
                         for t in self.target_tables(cfg) for c in new]) + "\n"
        all_cols = [{"column_name": c["name"]} for c in cfg["columns"]]
        return {self.config_path(obj): yaml.safe_dump(cfg, sort_keys=False),
                self.ddl_path(obj): self._ddl(req["id"], obj, cfg["target_schema"], version, all_cols),
                self.migration_path(obj, version): mig, **self._controlm_files(cfg)}

    def publish(self, req):
        """Deploy strictly from what is merged on main."""
        if req.get("request_type") == "SCHEMA_CHANGE":
            return self.publish_change(req)
        obj = req["object"]
        cfg = self.live_config(obj)
        key, load, target = self.key(obj), cfg["load"], cfg.get("target_schema", "raw")
        steps = []
        schema_sql = repo.read_main(self.schema_path(target))
        with wh.wh() as c:
            if schema_sql:
                c.execute(schema_sql)
                steps.append(f"Executed {self.schema_path(target)} — schema '{target}' created")
            c.execute(repo.read_main(self.ddl_path(obj)))
            c.execute("DELETE FROM ctl.source_registry WHERE object_key=?", [key])
            c.execute("INSERT INTO ctl.source_registry VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,TRUE,current_timestamp)",
                      [key, self.source, obj, self.pattern, load["type"], ",".join(load["primary_keys"]),
                       load.get("watermark_column"), load.get("lookback_minutes") or 0,
                       f"stg.{key}" if self.pattern == "BATCH_CSV" else None, f"{target}.{key}", cfg["schema_policy"],
                       load.get("volume_drop_pct"), json.dumps(cfg["schedule"]),
                       json.dumps({k: v for k, v in cfg.items() if k != "columns"})])
            c.execute("DELETE FROM ctl.expected_schema WHERE object_key=?", [key])
            c.executemany("INSERT INTO ctl.expected_schema VALUES (?,?,?,?,?,?,'CONFIG')",
                          [[key, col["name"], col["type"], col["nullable"], col["pk"], i]
                           for i, col in enumerate(cfg["columns"], 1)])
            c.execute("INSERT INTO ctl.watermark SELECT ?, TIMESTAMP '1900-01-01', NULL, current_timestamp "
                      "WHERE NOT EXISTS (SELECT 1 FROM ctl.watermark WHERE object_key=?)", [key, key])
        steps += [f"Executed {self.ddl_path(obj)} from main → {target}.{key}",
                  f"Registered {key} in ctl.source_registry",
                  f"Loaded {len(cfg['columns'])} columns into ctl.expected_schema (v1)"]
        return steps + self.on_publish(cfg) + self._deploy_controlm()

    def publish_change(self, req):
        obj = req["object"]
        cfg = self.live_config(obj)
        key, version = self.key(obj), cfg["schema_version"]
        new = {c["column_name"] for c in req["meta"]["new_columns"]}
        mig_path = self.migration_path(obj, version)
        with wh.wh() as c:
            c.execute(repo.read_main(mig_path))
            c.execute("DELETE FROM ctl.expected_schema WHERE object_key=?", [key])
            c.executemany("INSERT INTO ctl.expected_schema VALUES (?,?,?,?,?,?,'CONFIG')",
                          [[key, col["name"], col["type"], col["nullable"], col["pk"], i]
                           for i, col in enumerate(cfg["columns"], 1)])
            c.execute("UPDATE ctl.source_registry SET config=? WHERE object_key=?",
                      [json.dumps({k: v for k, v in cfg.items() if k != "columns"}), key])
        return [f"Executed migration {mig_path} from main", f"Added {sorted(new)} to {', '.join(self.target_tables(cfg))}",
                f"ctl.expected_schema now at v{version} ({len(cfg['columns'])} columns)"] + self._deploy_controlm()
