import pandas as pd
import ui
import streamlit as st

from core import repo, state, warehouse as wh, workflow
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
    if PR_MODE == "github" and pr["url"]:
        b1, b2, b3, _ = st.columns([1, 1, 1, 2])
        b1.link_button(f"Open PR #{pr['number']} on GitHub", pr["url"], icon=":material/open_in_new:", type="primary")
        b2.link_button("Files changed", f"{pr['url']}/files", icon=":material/difference:")
        b3.link_button("Repository", repo.repo_url(), icon=":material/folder_open:")
        if pr["status"] == "OPEN":
            try:
                gh_state = repo.pr_state(pr["number"])
                st.markdown(f'<span class="muted">GitHub status:</span> <b>{gh_state}</b>', unsafe_allow_html=True)
            except Exception as e:
                st.warning(f"Could not read PR status from GitHub: {e}")
    else:
        st.info("Local PR mode — the PR lives in `runtime/config-repo`. Set `PR_MODE=github` in `.env` to raise real "
                "PRs on GitHub (see README).", icon=":material/info:")
    t1, t2, t3, t4 = st.tabs([f"Files changed ({len(pr['files'])})", "Diff", "Approvals", "Repository (main)"])
    with t1:
        for f in pr["files"]:
            with st.expander(f"`{f}`"):
                content = (repo.read_main(f) if pr["status"] == "MERGED"
                           else repo.repo().git.show(f"{pr['branch']}:{f}"))
                st.code(content or "", language="sql" if f.endswith(".sql") else
                        "json" if f.endswith(".json") else "yaml")
    with t2:
        st.code(pr["diff"], language="diff")
    with t3:
        st.dataframe(pd.DataFrame(state.approvals(req["id"]))[["role", "status", "rule", "comment", "ts"]],
                     hide_index=True, width="stretch")
    with t4:
        files = repo.list_main()
        st.caption(f"{len(files)} files on main" + (f" · {repo.repo_url()}" if repo.repo_url() else ""))
        f = st.selectbox("File", files, key="repo_file")
        if f:
            st.code(repo.read_main(f) or "", language="sql" if f.endswith(".sql") else
                    "json" if f.endswith(".json") else "yaml")

    if pr["status"] == "OPEN":
        label = "Approve & merge PR" if PR_MODE == "local" else "Merge on GitHub & deploy"
        if PR_MODE == "github":
            st.caption("Merges the PR through the GitHub API (or, if a reviewer already merged it on github.com, "
                       "just deploys).")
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
