import pandas as pd
import ui
import streamlit as st

from core import state, workflow
from core.adapters import ADAPTERS

ss = st.session_state
ui.head("Approver · Queue", "Approval queue",
        "All approvers see the same request at the same time. Approve for each role you hold; when every role has "
        "approved, the code changes and pull request are generated automatically.")

if done := ss.get("ap_done"):
    rid, msg = done
    req = state.get_request(rid)
    pr = state.pr_for_request(rid)
    with st.container(border=True):
        ui.section(msg)
        ui.journey(req["status"])
        if pr:
            st.markdown(f"Pull request **{pr['title']}** created on branch `{pr['branch']}` with "
                        f"{len(pr['files'])} file(s).")
            if pr["url"]:
                st.link_button(f"Open PR #{pr['number']} on GitHub", pr["url"], icon=":material/open_in_new:")
            if st.button("Review pull request", type="primary", icon=":material/merge:"):
                ss.pop("ap_done")
                ui.goto("prs", pr_focus=pr["id"])

my_roles = ss.get("approver_roles", [])
queue = state.list_requests(["PENDING_APPROVAL"])
if not queue:
    st.info("The queue is empty. Submit a request as a Requester to see it here.")

for req in queue:
    rid, ad = req["id"], ADAPTERS[req["source"]]
    m, s = req["meta"], req["schedule_json"]
    change = req["request_type"] == "SCHEMA_CHANGE"
    appr = state.approvals(rid)
    with st.container(border=True):
        t1, t2 = st.columns([4, 1])
        kind = "Schema change" if change else ("Onboarding · new schema" if m.get("new_schema") else "Onboarding")
        t1.markdown(f"### #{rid} · {req['source']}.{req['object']}")
        t1.markdown(f'{ui.pill(req["status"])} &nbsp; <span class="pill blue">{kind}</span> &nbsp; '
                    f'<span class="muted">by {req["requester"]} · {req["created_at"]}</span>', unsafe_allow_html=True)
        c1, c2, c3 = st.columns(3)
        c1.markdown(f'<div class="kv"><b>Owner</b> {m.get("owner")}<br><b>Classification</b> '
                    f'{m.get("classification")}<br><b>Target</b> {m.get("target_schema", "raw")}.'
                    f'{ad.key(req["object"])}</div>', unsafe_allow_html=True)
        c2.markdown(f'<div class="kv"><b>Frequency</b> {s["frequency"]}<br><b>Load type</b> {s["load_type"]}<br>'
                    f'<b>Drift policy</b> {s["schema_policy"]}</div>', unsafe_allow_html=True)
        extra = {k: v for k, v in m.items() if k not in ("owner", "classification", "description", "new_columns",
                                                          "target_schema", "new_schema")}
        c3.markdown('<div class="kv">' + "<br>".join(f"<b>{k}</b> {v}" for k, v in extra.items()) + "</div>",
                    unsafe_allow_html=True)

        tabs = st.tabs(["Approvals", "New columns" if change else "Schema", "Code changes (PR preview)"])
        with tabs[0]:
            st.dataframe(pd.DataFrame(appr)[["role", "status", "rule", "comment", "ts"]], hide_index=True,
                         width="stretch")
        with tabs[1]:
            st.dataframe(pd.DataFrame(req["schema_json"]), hide_index=True, width="stretch")
        with tabs[2]:
            for path, content in ad.files(req).items():
                with st.expander(path):
                    st.code(content, language="sql" if path.endswith(".sql") else
                            "json" if path.endswith(".json") else "yaml")

        pending = [a for a in appr if a["status"] == "PENDING"]
        mine = [a for a in pending if a["role"] in my_roles]
        if not mine:
            st.caption(f"Waiting for: {', '.join(a['role'] for a in pending)} (not in your roles)")
            continue
        comment = st.text_input("Decision comment", key=f"c_{rid}", placeholder="Optional for approval")
        cols = st.columns(len(mine) + 2)
        for i, a in enumerate(mine):
            if cols[i].button(f"Approve as {a['role']}", key=f"a_{rid}_{a['role']}", type="primary",
                              icon=":material/check:"):
                workflow.decide(rid, a["role"], True, comment, ss.get("approver"))
                after = state.get_request(rid)["status"]
                ss.ap_done = (rid, f"#{rid} fully approved — code changes generated and PR raised"
                              if after == "PR_OPEN" else f"#{rid} approved as {a['role']}")
                st.rerun()
        if cols[len(mine)].button("Reject", key=f"r_{rid}", icon=":material/close:"):
            workflow.decide(rid, mine[0]["role"], False, comment or "Rejected", ss.get("approver"))
            st.rerun()
