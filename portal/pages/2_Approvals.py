import pandas as pd
import ui
import streamlit as st

from core import rules, state, workflow
from core.adapters import ADAPTERS

ui.page("Approvals", "✅", "Every approver sees the same request at the same time. Routine requests are "
        "auto-approved by agreed rules.")

role = st.selectbox("Acting as", rules.ROLES)
who = st.text_input("Your name", f"{role.split()[0].lower()}.approver")

pending = state.pending_for_role(role)
if not pending:
    st.info(f"Nothing waiting for **{role}**.")

for req in pending:
    rid, ad = req["id"], ADAPTERS[req["source"]]
    with st.container(border=True):
        st.subheader(f"#{rid} · {req['source']}.{req['object']}")
        m, s = req["meta"], req["schedule_json"]
        c1, c2, c3 = st.columns(3)
        c1.markdown(f"**Requested by** {req['requester']}  \n**Owner** {m.get('owner')}  \n"
                    f"**Classification** {m.get('classification')}")
        c2.markdown(f"**Frequency** {s['frequency']}  \n**Load type** {s['load_type']}  \n"
                    f"**Schema policy** {s['schema_policy']}")
        c3.markdown("  \n".join(f"**{k}** {v}" for k, v in m.items()
                                if k not in ("owner", "classification", "description")))
        st.markdown("**Approval routing**")
        st.dataframe(pd.DataFrame(state.approvals(rid))[["role", "status", "rule", "comment"]],
                     hide_index=True, width="stretch")
        with st.expander("Schema"):
            st.dataframe(pd.DataFrame(req["schema_json"]), hide_index=True, width="stretch")
        with st.expander("Files that will be raised in the PR"):
            for path, content in ad.files(req).items():
                st.caption(path)
                st.code(content, language="sql" if path.endswith(".sql") else
                        "json" if path.endswith(".json") else "yaml")
        comment = st.text_input("Comment", key=f"c_{rid}")
        b1, b2, _ = st.columns([1, 1, 4])
        if b1.button("Approve", key=f"a_{rid}", type="primary"):
            workflow.decide(rid, role, True, comment, who)
            st.rerun()
        if b2.button("Reject", key=f"r_{rid}"):
            workflow.decide(rid, role, False, comment or "rejected", who)
            st.rerun()

st.divider()
st.subheader("All requests in approval")
rows = []
for r in state.list_requests(["PENDING_APPROVAL"]):
    for a in state.approvals(r["id"]):
        rows.append({"#": r["id"], "Object": f"{r['source']}.{r['object']}", "Role": a["role"],
                     "Status": a["status"], "Rule": a["rule"]})
st.dataframe(rows, hide_index=True, width="stretch") if rows else st.caption("None.")

recent = [r for r in state.list_requests(["PR_OPEN", "REJECTED"])][:5]
if recent:
    st.subheader("Recently decided")
    for r in recent:
        st.markdown(f"#{r['id']} {r['source']}.{r['object']} — {ui.badge(r['status'])}")
    st.caption("Next: open **Pull Requests** in the sidebar.")
