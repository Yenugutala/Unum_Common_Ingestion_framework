"""Control-M jobs-as-code: one folder per source, regenerated from every config on main, deployed via Automation API.

Real deploy needs CTM_ENDPOINT (e.g. https://ctm.unum.com:8443/automation-api) and CTM_TOKEN in .env;
otherwise deploy is simulated and the scheduler inside the portal runs the jobs.
"""
import json
import os

import requests

CTM_ENDPOINT = os.getenv("CTM_ENDPOINT", "")
CTM_TOKEN = os.getenv("CTM_TOKEN", "")
CTM_SERVER = os.getenv("CTM_SERVER", "ctm-prod")


def folder_path(source):
    return f"controlm/{source.lower()}_ingestion.json"


def _when(cfg):
    trig = cfg["schedule"]["trigger"]
    if trig["type"] == "interval":
        mins = trig.get("minutes") or max(1, trig.get("seconds", 60) // 60)
        return {"When": {"FromTime": "0000", "ToTime": ">"}, "Rerun": {"Every": str(mins), "Units": "Minutes"}}
    hour, minute = str(trig.get("hour", "*")), int(trig.get("minute", 0))
    if hour == "*":
        return {"When": {"FromTime": f"00{minute:02d}", "ToTime": ">"}, "Rerun": {"Every": "1", "Units": "Hours"}}
    if "/" in hour:
        start = int(hour.split("-")[0])
        return {"When": {"FromTime": f"{start:02d}{minute:02d}", "ToTime": ">"},
                "Rerun": {"Every": hour.split("/")[1], "Units": "Hours"}}
    return {"When": {"FromTime": f"{int(hour):02d}{minute:02d}"}}


def _job(cfg):
    src, obj = cfg["source_system"], cfg["object_name"]
    if cfg["pattern"] == "CDC_KAFKA":  # stream runs continuously; Control-M owns the daily reconciliation
        name, cmd, when = f"{src}_{obj}_RECON", f"ingest-cli reconcile --object {src.lower()}_{obj.lower()}", \
            {"When": {"FromTime": "0700"}}
    elif cfg["pattern"] == "BATCH_CSV":
        name, cmd, when = f"{src}_{obj}_EXTRACT_LOAD", \
            f"docker run edapi-async-downloader --object {obj} --env %%ENV", _when(cfg)
    else:
        name, cmd, when = f"{src}_{obj}_OFL_TO_RAW", f"ingest-cli snapshot --object {src.lower()}_{obj.lower()}", \
            _when(cfg)
    job = {"Type": "Job:Command", "Command": cmd, "RunAs": "svc_ingest", "Host": "ingest-agents",
           "Description": f"{src}.{obj} · schema v{cfg.get('schema_version', 1)} · request #{cfg['request_id']}",
           **when,
           "Notify": {"Type": "Notify:NotOK", "Message": f"{name} failed — see CTL.RUN_LOG",
                      "Destination": "data-ops@unum.com"}}
    return name, job


def folder(source, configs):
    f = {"Type": "Folder", "ControlmServer": CTM_SERVER, "Application": "DataIngestion",
         "SubApplication": source, "OrderMethod": "Automatic"}
    for cfg in sorted(configs, key=lambda c: c["request_id"]):
        name, job = _job(cfg)
        f[name] = job
    return json.dumps({f"UNUM_INGEST_{source}": f}, indent=2)


def deploy(definition_json):
    if not (CTM_ENDPOINT and CTM_TOKEN):
        return "Control-M deploy simulated (set CTM_ENDPOINT/CTM_TOKEN for a real Automation API deploy)"
    r = requests.post(f"{CTM_ENDPOINT}/deploy", headers={"Authorization": f"Bearer {CTM_TOKEN}"},
                      files={"definitionsFile": ("jobs.json", definition_json, "application/json")}, timeout=60)
    r.raise_for_status()
    return f"Deployed to Control-M via Automation API ({len(r.json())} objects)"
