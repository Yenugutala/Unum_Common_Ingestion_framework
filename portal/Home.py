import ui
import streamlit as st

from core import state, warehouse as wh

ui.page("Ingestion Onboarding Portal", "🚀", "One front door for FINEOS, Navalink and Workday — request, approve, "
        "PR, publish. People decide; the pipeline does the setup.")

reqs = state.list_requests()
runs = wh.df("SELECT status FROM ctl.run_log WHERE started_at > current_timestamp - INTERVAL 1 DAY")
c = st.columns(5)
c[0].metric("Requests", len(reqs))
c[1].metric("Awaiting approval", sum(r["status"] == "PENDING_APPROVAL" for r in reqs))
c[2].metric("Open PRs", sum(r["status"] == "PR_OPEN" for r in reqs))
c[3].metric("Live objects", int(wh.one("SELECT COUNT(*) FROM ctl.source_registry WHERE active")[0]))
c[4].metric("Failed runs (24h)", int(runs["status"].str.startswith("FAILED").sum()) if len(runs) else 0)

st.subheader("How it works")
st.markdown("""
| Step | Page | What happens |
|---|---|---|
| 1 | **New Request** | Pick a source and an object from the catalog → sample is fetched → schema detected and reviewed |
| 2 | **New Request** | Choose the schedule and load settings → submit |
| 3 | **Approvals** | Approvers act in parallel; pre-approval rules auto-approve routine requests |
| 4 | **Pull Requests** | Generated YAML, DDL and connector configs land as a PR on the config repo |
| 5 | **Pull Requests** | Merge → publish from `main`: tables, registry, schedule, first load |
| 6 | **Tracker / Ops** | Live status, run log, data-quality results, alerts, failure simulation |
""")

if reqs:
    st.subheader("Recent requests")
    st.dataframe([{"#": r["id"], "Source": r["source"], "Object": r["object"], "Status": ui.badge(r["status"]),
                   "Requester": r["requester"], "Updated": r["updated_at"]} for r in reqs[:10]],
                 hide_index=True, width="stretch")
