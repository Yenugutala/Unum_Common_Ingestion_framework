import ui
import streamlit as st

from core import rules, state

st.set_page_config(page_title="Unum · Ingestion Onboarding", page_icon="🔷", layout="wide",
                   initial_sidebar_state="expanded")
ui.boot()
ss = st.session_state
ss.setdefault("role", "Requester")
if ss.pop("force_role", False) or "role_picker" not in ss:
    ss.role_picker = ss.role

with st.sidebar:
    st.markdown("**Workspace**")
    role = st.segmented_control("Persona", ["Requester", "Approver"], key="role_picker",
                                label_visibility="collapsed")
    if role and role != ss.role:
        ss.role = role
        st.rerun()
    if ss.role == "Requester":
        ss.user = st.text_input("Signed in as", ss.get("user", "kiran.y"))
    else:
        ss.approver = st.text_input("Signed in as", ss.get("approver", "a.reviewer"))
        ss.approver_roles = st.multiselect("Approval roles", rules.ROLES, ss.get("approver_roles", rules.ROLES))
        pending = sum(1 for r in state.list_requests(["PENDING_APPROVAL"]) for a in state.approvals(r["id"])
                      if a["status"] == "PENDING" and a["role"] in ss.approver_roles)
        st.markdown(f'<span class="rolechip">{pending} approval(s) waiting</span>', unsafe_allow_html=True)
    st.divider()

P = {
    "home": st.Page("views/home.py", title="Dashboard", icon=":material/space_dashboard:", url_path="home",
                    default=True),
    "new": st.Page("views/new_request.py", title="New onboarding request", icon=":material/add_circle:",
                   url_path="new-request"),
    "change": st.Page("views/change_request.py", title="Schema change request", icon=":material/schema:",
                      url_path="change-request"),
    "tracker": st.Page("views/tracker.py", title="Request tracker", icon=":material/timeline:", url_path="tracker"),
    "approvals": st.Page("views/approvals.py", title="Approval queue", icon=":material/fact_check:",
                         url_path="approvals"),
    "prs": st.Page("views/pull_requests.py", title="Pull requests", icon=":material/merge:", url_path="pull-requests"),
    "ops": st.Page("views/ops.py", title="Operations", icon=":material/monitoring:", url_path="ops"),
}
menu = ({"Requester": [P["home"], P["new"], P["change"], P["tracker"]]} if ss.role == "Requester" else
        {"Approver": [P["home"], P["approvals"], P["prs"]], "Platform": [P["tracker"], P["ops"]]})
nav = st.navigation(menu)
ui.shell()
if (target := ss.pop("goto", None)) and P[target] in [p for group in menu.values() for p in group]:
    st.switch_page(P[target])
nav.run()
