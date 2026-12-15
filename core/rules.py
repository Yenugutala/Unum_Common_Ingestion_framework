"""Pre-approval rules: agreed once with each approving team, applied automatically to every request."""
PREAPPROVED_NAVALINK_SCHEMAS = {"dbo"}
NAVALINK_ROW_LIMIT = 10_000
ROLES = ["Data Governance", "Principal Engineer", "Platform Architecture"]


def route(source, meta):
    routes = []
    if meta.get("classification") in ("Confidential", "PII"):
        routes.append(dict(role="Data Governance", status="PENDING", rule="GOV-02: Confidential/PII data needs review"))
    else:
        routes.append(dict(role="Data Governance", status="AUTO_APPROVED", rule="GOV-01: Internal data pre-approved"))
    if source == "NAVALINK":
        ok = meta.get("schema") in PREAPPROVED_NAVALINK_SCHEMAS and meta.get("row_count", 0) < NAVALINK_ROW_LIMIT
        routes.append(dict(role="Principal Engineer", status="AUTO_APPROVED" if ok else "PENDING",
                           rule="NAV-01: pre-approved schema and < 10k rows" if ok
                           else "NAV-02: outside pre-approved schemas or large table"))
    if source == "WORKDAY":
        routes.append(dict(role="Platform Architecture", status="AUTO_APPROVED",
                           rule="WD-01: Workday RaaS pattern approved once (2026-12-01)"))
    return routes
