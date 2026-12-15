import pandas as pd
import ui
import streamlit as st

from core import scheduler, state, warehouse as wh
from core.adapters import ADAPTERS

ui.page("Tracker", "📍", "Where is my request? No chasing — every step is visible.")

reqs = state.list_requests()
if not reqs:
    st.info("No requests yet.")
    st.stop()

st.dataframe([{"#": r["id"], "Source": r["source"], "Object": r["object"], "Status": ui.badge(r["status"]),
               "Requester": r["requester"], "Created": r["created_at"], "Updated": r["updated_at"]} for r in reqs],
             hide_index=True, width="stretch")

rid = st.selectbox("Request", [r["id"] for r in reqs],
                   format_func=lambda i: next(f"#{r['id']} {r['source']}.{r['object']} — {r['status']}"
                                              for r in reqs if r["id"] == i))
req = state.get_request(rid)
ui.journey(req["status"])

c1, c2 = st.columns(2)
with c1:
    st.markdown("**Approvals**")
    st.dataframe(pd.DataFrame(state.approvals(rid))[["role", "status", "rule", "comment", "ts"]],
                 hide_index=True, width="stretch")
    s = req["schedule_json"]
    st.markdown("**Schedule**")
    st.markdown(f"{s['frequency']} · `{s['trigger']}` · load **{s['load_type']}** · policy **{s['schema_policy']}**")
    if req["status"] == "LIVE":
        nxt = scheduler.next_run(ADAPTERS[req["source"]].key(req["object"]))
        st.success(f"Next scheduled run: {nxt:%Y-%m-%d %H:%M:%S}" if nxt else "Not scheduled")
with c2:
    st.markdown("**Timeline**")
    st.dataframe(pd.DataFrame(state.events(rid))[["ts", "status", "message"]], hide_index=True,
                 width="stretch", height=360)

if req["status"] == "LIVE":
    key = ADAPTERS[req["source"]].key(req["object"])
    st.markdown("**Run history**")
    st.dataframe(wh.df("SELECT batch_id, status, source_rows, loaded_rows, inserted, updated, deleted, "
                       "error_message, started_at, ended_at FROM ctl.run_log WHERE object_key=? "
                       "ORDER BY started_at DESC LIMIT 20", [key]), hide_index=True, width="stretch")
