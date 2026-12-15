import pandas as pd
import ui
import streamlit as st

from core import scheduler, state, warehouse as wh
from core.adapters import ADAPTERS

ss = st.session_state
ui.head("Tracker", "Request tracker", "Where is my request? Every step, decision and deployment is visible.")

reqs = state.list_requests()
if ss.role == "Requester" and st.toggle("Only my requests", value=True):
    reqs = [r for r in reqs if r["requester"] == ss.get("user")]
if not reqs:
    st.info("No requests yet.")
    st.stop()

with st.container(border=True):
    st.dataframe(pd.DataFrame([{"Request": f"#{r['id']}", "Type": r["request_type"].replace("_", " ").title(),
                                "Source": r["source"], "Object": r["object"],
                                "Status": ui.STATUS.get(r["status"], (r["status"],))[0], "Requester": r["requester"],
                                "Created": r["created_at"], "Updated": r["updated_at"]} for r in reqs]),
                 hide_index=True, width="stretch")

rid = st.selectbox("Request", [r["id"] for r in reqs],
                   format_func=lambda i: next(f"#{r['id']} · {r['source']}.{r['object']} · "
                                              f"{r['request_type'].replace('_', ' ').lower()}" for r in reqs
                                              if r["id"] == i))
req = state.get_request(rid)
with st.container(border=True):
    st.markdown(f"### #{rid} · {req['source']}.{req['object']} &nbsp; {ui.pill(req['status'])}",
                unsafe_allow_html=True)
    ui.journey(req["status"])
    c1, c2 = st.columns(2)
    with c1:
        ui.section("Approvals")
        st.dataframe(pd.DataFrame(state.approvals(rid))[["role", "status", "rule", "comment"]], hide_index=True,
                     width="stretch")
        s = req["schedule_json"]
        ui.section("Schedule")
        st.markdown(f'<div class="kv">{s["frequency"]} · load <b>{s["load_type"]}</b> · policy '
                    f'<b>{s["schema_policy"]}</b></div>', unsafe_allow_html=True)
        if req["status"] == "LIVE":
            nxt = scheduler.next_run(ADAPTERS[req["source"]].key(req["object"]))
            st.success(f"Next scheduled run: {nxt:%Y-%m-%d %H:%M:%S}" if nxt else "Schedule paused")
        if pr := state.pr_for_request(rid):
            st.markdown(f'<div class="kv"><b>PR</b> {pr["title"]} · {ui.pill(pr["status"])}</div>',
                        unsafe_allow_html=True)
            if pr["url"]:
                st.link_button(f"Open PR #{pr['number']} on GitHub", pr["url"], icon=":material/open_in_new:")
    with c2:
        ui.section("Timeline")
        st.dataframe(pd.DataFrame(state.events(rid))[["ts", "status", "message"]], hide_index=True,
                     width="stretch", height=340)

if req["status"] == "LIVE":
    key = ADAPTERS[req["source"]].key(req["object"])
    with st.container(border=True):
        ui.section("Run history")
        st.dataframe(wh.df("SELECT batch_id, status, source_rows, loaded_rows, inserted, updated, deleted, "
                           "error_message, started_at, ended_at FROM ctl.run_log WHERE object_key=? "
                           "ORDER BY started_at DESC LIMIT 20", [key]), hide_index=True, width="stretch")
