"""Approval routing. Pre-approval rules (agreed once with each team) can be switched on to skip routine reviews."""
from . import state

PREAPPROVED_NAVALINK_SCHEMAS = {"dbo"}
NAVALINK_ROW_LIMIT = 10_000
ROLES = ["Data Governance", "Principal Engineer", "Platform Architecture"]


def preapproval_enabled():
    return state.get_setting("preapproval", "off") == "on"


def route(source, meta, request_type="ONBOARD"):
    auto = preapproval_enabled()
    routes = {}

    def add(role, can_auto, auto_rule, review_rule):
        if role in routes and routes[role]["status"] == "PENDING":
            return
        ok = auto and can_auto
        routes[role] = dict(role=role, status="AUTO_APPROVED" if ok else "PENDING", rule=auto_rule if ok else review_rule)

    sensitive = meta.get("classification") in ("Confidential", "PII")
    if request_type == "SCHEMA_CHANGE":
        add("Data Governance", not sensitive, "CHG-01: additive column change on Internal data",
            "CHG-02: review new columns for sensitive data")
    else:
        add("Data Governance", not sensitive, "GOV-01: Internal data pre-approved",
            "GOV-02: confirm classification, owner and retention")
        if source == "NAVALINK":
            small = meta.get("schema") in PREAPPROVED_NAVALINK_SCHEMAS and meta.get("row_count", 0) < NAVALINK_ROW_LIMIT
            add("Principal Engineer", small, "NAV-01: pre-approved schema and < 10k rows",
                "NAV-02: approve CDC on this source table")
        if source == "WORKDAY":
            add("Platform Architecture", True, "WD-01: Workday RaaS pattern approved once",
                "WD-02: approve OpenFlow Workday connector usage")
    if meta.get("new_schema"):
        for role in ("Platform Architecture", "Data Governance"):
            routes.pop(role, None)
            add(role, False, "", f"SCH-01: new schema '{meta['target_schema']}' needs Architecture + Governance")
    return list(routes.values())
