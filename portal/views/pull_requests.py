import pandas as pd
import ui
import streamlit as st

from core import state, warehouse as wh, workflow
from core.adapters import ADAPTERS
from core.config import PR_MODE

ss = st.session_state
ui.head("Approver · Pull requests", "Pull requests",
        "Generated code lands on the ingestion-config repo. Merging to main deploys it: DDL, registry, Control-M "
        "jobs and the first load.")

prs = state.list_prs()
if not prs:
    st.info("No pull requests yet — fully approve a request first.")
    st.stop()

ids = [p["id"] for p in prs]
focus = ss.pop("pr_focus", None)
pr_id = st.selectbox("Pull request", ids, index=ids.index(focus) if focus in ids else 0,
                     format_func=lambda i: next(f"#{p['number'] or p['id']} · {p['title']} · {p['status']}"
                                                for p in prs if p["id"] == i))
pr = state.get_pr(pr_id)
req = state.get_request(pr["request_id"])

with st.container(border=True):
    st.markdown(f"### {pr['title']}")
    st.markdown(f'{ui.pill(pr["status"])} &nbsp; <code>{pr["branch"]}</code> → <code>main</code> &nbsp; '
                f'<span class="muted">opened {pr["created_at"]} · requested by {req["requester"]}</span>',
                unsafe_allow_html=True)
    if PR_MODE == "github":
        st.markdown(f"[Open on GitHub]({pr['url']})")
    t1, t2, t3 = st.tabs([f"Files changed ({len(pr['files'])})", "Diff", "Approvals"])
    with t1:
        st.markdown("\n".join(f"- `{f}`" for f in pr["files"]))
    with t2:
        st.code(pr["diff"], language="diff")
    with t3:
        st.dataframe(pd.DataFrame(state.approvals(req["id"]))[["role", "status", "rule", "comment", "ts"]],
                     hide_index=True, width="stretch")

    if pr["status"] == "OPEN":
        label = "Approve & merge PR" if PR_MODE == "local" else "Check GitHub merge status & publish"
        if PR_MODE == "github":
            st.caption("Review and merge the PR on GitHub, then publish from here.")
        if st.button(label, type="primary", icon=":material/merge:"):
            try:
                with st.spinner("Merging → deploying from main → Control-M → first load…"):
                    workflow.merge_pr(pr_id, ss.get("approver", "reviewer"))
                ss.pr_focus = pr_id
                st.rerun()
            except Exception as e:
                st.error(str(e))

if pr["status"] == "MERGED":
    with st.container(border=True):
        ui.section("Deployment")
        ui.journey(req["status"])
        ev = [e for e in state.events(req["id"]) if e["status"] in ("MERGED", "PUBLISHING", "LIVE", "PUBLISH_FAILED")]
        st.dataframe(pd.DataFrame(ev)[["ts", "status", "message"]], hide_index=True, width="stretch")
        key = ADAPTERS[req["source"]].key(req["object"])
        runs = wh.df("SELECT batch_id, status, source_rows, loaded_rows, inserted, updated, deleted, error_message, "
                     "started_at FROM ctl.run_log WHERE object_key=? ORDER BY started_at DESC LIMIT 5", [key])
        if len(runs):
            st.markdown("**Latest runs**")
            st.dataframe(runs, hide_index=True, width="stretch")
