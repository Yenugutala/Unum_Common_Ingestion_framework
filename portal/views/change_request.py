import pandas as pd
import ui
import streamlit as st

from core import rules, state, warehouse as wh, workflow
from core.adapters import ADAPTERS
from core.schema import TYPES

ss = st.session_state
ui.head("Requester · Schema change", "Schema change request",
        "Add new source columns to a live object. The change is versioned, reviewed and shipped as a migration in a PR.")

if rid := ss.get("nc_submitted"):
    req = state.get_request(rid)
    with st.container(border=True):
        ui.section(f"Change request #{rid} submitted · {req['source']}.{req['object']}")
        st.markdown(ui.pill(req["status"]), unsafe_allow_html=True)
        ui.journey(req["status"])
        st.dataframe(pd.DataFrame(state.approvals(rid))[["role", "status", "rule"]], hide_index=True,
                     width="stretch")
        c1, c2, _ = st.columns([1.3, 1, 3])
        if c1.button("Switch to Approver → review", type="primary", icon=":material/fact_check:"):
            ss.pop("nc_submitted")
            ui.goto("approvals", role="Approver")
        if c2.button("Another change", icon=":material/add:"):
            ss.pop("nc_submitted")
            st.rerun()
    st.stop()

live = wh.df("SELECT source_system, object_name, object_key, raw_table, schema_policy, config "
             "FROM ctl.source_registry WHERE active ORDER BY 1, 2")
if live.empty:
    st.info("No live objects yet — onboard one first.")
    st.stop()
options = [f"{r.source_system}:{r.object_name}" for r in live.itertuples()]
default = options.index(ss["nc_obj"]) if ss.get("nc_obj") in options else 0
pick = st.selectbox("Live object", options, index=default)
src, obj = pick.split(":")
ad = ADAPTERS[src]
reg = live[(live.source_system == src) & (live.object_name == obj)].iloc[0]
cfg = ad.live_config(obj)
key = ad.key(obj)
if ss.get("nc_obj") != pick:
    ss.nc_obj, ss.nc_diff = pick, None

c1, c2 = st.columns([3, 2])
with c1.container(border=True):
    ui.section(f"Current schema · v{cfg.get('schema_version', 1)}")
    st.markdown(f'<div class="kv"><b>Target</b> {reg.raw_table} · <b>Drift policy</b> {reg.schema_policy} · '
                f'<b>Owner</b> {cfg.get("owner")} · <b>Classification</b> {cfg.get("classification")}</div>',
                unsafe_allow_html=True)
    st.dataframe(pd.DataFrame(cfg["columns"]), hide_index=True, width="stretch", height=260)
    if cfg.get("change_history"):
        with st.expander("Change history"):
            st.dataframe(pd.DataFrame(cfg["change_history"]), hide_index=True, width="stretch")
with c2.container(border=True):
    ui.section("Demo · simulate a source change")
    st.markdown('<div class="muted">The source team adds a column. With a STRICT policy the next load stops and '
                'the batch is quarantined until this change is approved.</div>', unsafe_allow_html=True)
    new_col = st.text_input("Column the source adds", "SOURCE_CHANNEL" if src != "NAVALINK" else "RISK_SCORE")
    if st.button("Add column in source system", icon=":material/add_column_right:"):
        ad.add_source_column(obj, new_col.strip().upper())
        st.toast(f"{new_col.upper()} added in {src}.{obj}")
    if (open_id := state.open_request_for(src, obj)):
        st.warning(f"Request #{open_id} for this object is already in progress.")
        st.stop()

with st.container(border=True):
    ui.section("Detect changes in the source")
    if st.button("Compare source with live schema", type="primary", icon=":material/difference:"):
        with st.spinner("Sampling source…"):
            df, meta = ad.sample(obj)
            proposed = ad.propose_schema(obj, df, meta)
        current = {c["name"] for c in cfg["columns"]}
        source_cols = {c["column_name"] for c in proposed}
        ss.nc_diff = {"new": [c for c in proposed if c["column_name"] not in current],
                      "removed": sorted(current - source_cols)}
    diff = ss.get("nc_diff")
    if diff is not None:
        if diff["removed"]:
            st.warning(f"Columns missing in source: {', '.join(diff['removed'])}. Removing columns is not "
                       f"automated — raise it with the data owner.")
        if not diff["new"]:
            st.success("Source matches the live schema — no new columns.")
        else:
            st.markdown(f"**{len(diff['new'])} new column(s) found** — select which to add and confirm types.")
            table = pd.DataFrame([{"add": True, "column_name": c["column_name"], "data_type": c["data_type"],
                                   "sample_value": c["sample_value"]} for c in diff["new"]])
            edited = st.data_editor(table, hide_index=True, width="stretch", disabled=["column_name", "sample_value"],
                                    column_config={"add": st.column_config.CheckboxColumn("Add"),
                                                   "data_type": st.column_config.SelectboxColumn(
                                                       "Data type", options=TYPES, required=True)})
            chosen = edited[edited["add"]].drop(columns=["add"]).to_dict("records")
            reason = st.text_input("Reason / business justification", "Source system added new attribute(s)")
            classification = st.selectbox("Classification of new columns", ["Internal", "Confidential", "PII"])
            meta = {"new_columns": chosen, "reason": reason, "classification": classification,
                    "owner": cfg.get("owner"), "from_version": cfg.get("schema_version", 1),
                    "target_schema": cfg.get("target_schema", "raw")}
            st.markdown("**Approvals this change will need**")
            st.dataframe(pd.DataFrame(rules.route(src, meta, "SCHEMA_CHANGE"))[["role", "status", "rule"]],
                         hide_index=True, width="stretch")
            if st.button("Submit schema change", type="primary", icon=":material/send:", disabled=not chosen):
                sched = {"frequency": cfg["schedule"]["frequency"], "trigger": cfg["schedule"]["trigger"],
                         "load_type": cfg["load"]["type"], "schema_policy": cfg["schema_policy"]}
                try:
                    rid = workflow.submit(src, obj, ss.get("user", "requester"), meta, chosen, sched, "SCHEMA_CHANGE")
                except ValueError as e:
                    st.error(str(e))
                    st.stop()
                ss.nc_diff, ss.nc_submitted = None, rid
                st.rerun()
