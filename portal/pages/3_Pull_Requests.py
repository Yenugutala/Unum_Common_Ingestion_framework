import ui
import streamlit as st

from core import repo, state, warehouse as wh, workflow
from core.adapters import ADAPTERS
from core.config import PR_MODE

ui.page("Pull Requests", "🔀", "Approved requests become PRs on the ingestion-config repo. Merging to main publishes.")

prs = state.list_prs()
if not prs:
    st.info("No PRs yet — approve a request first.")
    st.stop()

label = {p["id"]: f"{'🟣' if p['status'] == 'MERGED' else '🟢'} {p['title']} [{p['status']}]" for p in prs}
pr_id = st.selectbox("Pull request", list(label), format_func=label.get)
pr = state.get_pr(pr_id)
req = state.get_request(pr["request_id"])

c1, c2, c3 = st.columns(3)
c1.markdown(f"**Branch** `{pr['branch']}` → `main`")
c2.markdown(f"**Status** {pr['status']}  \n**Opened** {pr['created_at']}")
c3.markdown(f"**Link** [{pr['url']}]({pr['url']})" if PR_MODE == "github" else f"**Repo** `{pr['url']}`")

st.markdown("**Files changed**")
st.markdown("\n".join(f"- `{f}`" for f in pr["files"]))
with st.expander("Diff", expanded=pr["status"] == "OPEN"):
    st.code(pr["diff"], language="diff")

if pr["status"] == "OPEN":
    st.divider()
    who = st.text_input("Reviewer", "platform.reviewer")
    btn = "✅ Approve & merge PR" if PR_MODE == "local" else "🔄 Check GitHub merge status & publish"
    if PR_MODE == "github":
        st.caption("Review and merge the PR on GitHub, then click below to publish.")
    if st.button(btn, type="primary"):
        try:
            with st.spinner("Merging → deploying from main → scheduling → first load…"):
                steps = workflow.merge_pr(pr_id, who)
            st.session_state.published = (pr_id, steps)
            st.rerun()
        except Exception as e:
            st.error(str(e))

if st.session_state.get("published", (None,))[0] == pr_id or pr["status"] == "MERGED":
    st.subheader("Publish result")
    ui.journey(req["status"])
    st.dataframe([e for e in state.events(req["id"]) if e["status"] in ("MERGED", "PUBLISHING", "LIVE",
                                                                         "PUBLISH_FAILED")],
                 hide_index=True, width="stretch", column_order=["ts", "status", "message"])
    key = ADAPTERS[req["source"]].key(req["object"])
    runs = wh.df("SELECT batch_id, status, source_rows, loaded_rows, inserted, updated, deleted, error_message, "
                 "started_at FROM ctl.run_log WHERE object_key=? ORDER BY started_at DESC LIMIT 5", [key])
    if len(runs):
        st.markdown("**Latest runs**")
        st.dataframe(runs, hide_index=True, width="stretch")
    st.caption(f"Main branch now contains {len(repo.list_main())} files.")
