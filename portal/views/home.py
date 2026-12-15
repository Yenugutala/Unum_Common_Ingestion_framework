import pandas as pd
import ui
import streamlit as st

from core import state, warehouse as wh

ss = st.session_state
reqs = state.list_requests()
live = int(wh.one("SELECT COUNT(*) FROM ctl.source_registry WHERE active")[0])
failed = int(wh.one("SELECT COUNT(*) FROM ctl.run_log WHERE status LIKE 'FAILED%' "
                    "AND started_at > current_timestamp - INTERVAL 1 DAY")[0])

if ss.role == "Requester":
    ui.head("Requester workspace", f"Welcome, {ss.get('user', '')}",
            "Request new data, ask for schema changes and track every request in one place.")
    mine = [r for r in reqs if r["requester"] == ss.get("user")]
    ui.kpis([("My requests", len(mine)), ("Awaiting approval", sum(r["status"] == "PENDING_APPROVAL" for r in mine)),
             ("In delivery", sum(r["status"] in ("APPROVED", "PR_OPEN", "MERGED") for r in mine)),
             ("Live", sum(r["status"] == "LIVE" for r in mine))])
    st.write("")
    c1, c2 = st.columns(2)
    with c1.container(border=True):
        ui.section("Onboard a new object")
        st.markdown('<div class="muted">Pick from the FINEOS API catalog, Navalink tables or Workday reports. '
                    'Schema is detected for you.</div>', unsafe_allow_html=True)
        if st.button("Start new request", type="primary", icon=":material/add_circle:"):
            ui.goto("new")
    with c2.container(border=True):
        ui.section("Change an existing object")
        st.markdown('<div class="muted">Source added columns? Raise a schema change — it becomes a versioned '
                    'migration in a PR.</div>', unsafe_allow_html=True)
        if st.button("Request schema change", icon=":material/schema:"):
            ui.goto("change")
    rows = mine
else:
    ui.head("Approver workspace", f"Welcome, {ss.get('approver', '')}",
            "Review requests in parallel, approve the generated pull requests and watch them go live.")
    pend = [r for r in reqs if r["status"] == "PENDING_APPROVAL"]
    ui.kpis([("Pending approval", len(pend)), ("Open PRs", sum(r["status"] == "PR_OPEN" for r in reqs)),
             ("Live objects", live), ("Failed runs · 24h", failed)])
    st.write("")
    c1, c2 = st.columns(2)
    with c1.container(border=True):
        ui.section("Approval queue")
        st.markdown(f'<div class="muted">{len(pend)} request(s) need a decision.</div>', unsafe_allow_html=True)
        if st.button("Open approval queue", type="primary", icon=":material/fact_check:"):
            ui.goto("approvals")
    with c2.container(border=True):
        ui.section("Pull requests")
        st.markdown('<div class="muted">Approved requests become PRs on the ingestion-config repo.</div>',
                    unsafe_allow_html=True)
        if st.button("Review pull requests", icon=":material/merge:"):
            ui.goto("prs")
    rows = reqs

st.write("")
with st.container(border=True):
    ui.section("Recent requests")
    if not rows:
        st.markdown('<div class="muted">No requests yet.</div>', unsafe_allow_html=True)
    else:
        st.dataframe(pd.DataFrame([{"Request": f"#{r['id']}", "Type": r["request_type"].replace("_", " ").title(),
                                    "Source": r["source"], "Object": r["object"],
                                    "Status": ui.STATUS.get(r["status"], (r["status"],))[0],
                                    "Requester": r["requester"], "Updated": r["updated_at"]} for r in rows[:12]]),
                     hide_index=True, width="stretch")
