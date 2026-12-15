import datetime as dt
import random

import pandas as pd
import ui
import streamlit as st

from core import scheduler, workflow
from core.adapters import ADAPTERS
from core.schema import TYPES

ui.page("New Request", "📝", "Choose from the catalog → fetch sample → approve schema → set schedule → submit")
ss = st.session_state

src = st.radio("Source system", list(ADAPTERS), format_func=lambda s: ADAPTERS[s].label, horizontal=True)
ad = ADAPTERS[src]
if ss.get("nr_src") != src:
    for k in [k for k in ss if k.startswith("nr_")]:
        del ss[k]
    ss.nr_src = src

# ---- Step 1: catalog
st.header("1 · API catalog")
try:
    catalog = ad.discover()
except Exception as e:
    st.error(f"Source not reachable — is the mock API running? ({e})")
    st.stop()
st.dataframe(pd.DataFrame(catalog).drop(columns=["available"], errors="ignore"), hide_index=True,
             width="stretch")
names = [c["name"] for c in catalog]
obj = st.selectbox("Object to onboard", names,
                   format_func=lambda n: next(f"{c['name']} — {c['description']}"
                                              + (" (already live)" if c["onboarded"] else "") for c in catalog
                                              if c["name"] == n))
item = next(c for c in catalog if c["name"] == obj)
if ss.get("nr_obj") not in (None, obj):
    for k in ("nr_df", "nr_meta", "nr_schema", "nr_step"):
        ss.pop(k, None)

if not item.get("available", True):
    st.warning("No async API exists for this object yet. The one real build task goes to the FINEOS team's backlog.")
    if st.button("Raise API build request to FINEOS team"):
        st.success(f"Ticket FINEOS-API-{random.randint(1000, 9999)} raised with object details attached.")
    st.stop()
if item["onboarded"]:
    st.info("This object is already live — submitting again will re-onboard it (e.g. schema change).")

if st.button("🔍 Fetch sample & detect schema", type="primary"):
    with st.spinner("Calling source (async: submit → poll → download)…"):
        df, meta = ad.sample(obj)
    ss.update(nr_obj=obj, nr_df=df, nr_meta=meta, nr_schema=ad.propose_schema(obj, df, meta), nr_step=2)

# ---- Step 2: schema
if ss.get("nr_step", 0) >= 2:
    st.header("2 · Schema details")
    meta, df = ss.nr_meta, ss.nr_df
    st.caption(" · ".join(f"**{k}**: {v}" for k, v in meta.items() if k != "description"))
    with st.expander(f"Sample data ({len(df)} rows)"):
        st.dataframe(df.head(25), width="stretch")
    edited = st.data_editor(
        pd.DataFrame(ss.nr_schema), hide_index=True, width="stretch", key=f"editor_{src}_{obj}",
        disabled=["column_name", "ordinal", "sample_value"],
        column_config={"data_type": st.column_config.SelectboxColumn("data_type", options=TYPES, required=True),
                       "is_pk": st.column_config.CheckboxColumn("primary key"),
                       "is_nullable": st.column_config.CheckboxColumn("nullable")})
    if ss.nr_step == 2 and st.button("✅ Approve schema"):
        if not edited["is_pk"].any():
            st.error("Mark at least one primary key column.")
        else:
            ss.nr_schema, ss.nr_step = edited.to_dict("records"), 3
            st.rerun()
    if ss.nr_step >= 3:
        st.success(f"Schema approved — {len(ss.nr_schema)} columns, PK: "
                   f"{', '.join(c['column_name'] for c in ss.nr_schema if c['is_pk'])}")

# ---- Step 3: schedule
if ss.get("nr_step", 0) >= 3:
    st.header("3 · Schedule & load settings")
    schema = ss.nr_schema
    c1, c2, c3 = st.columns(3)
    freq = c1.selectbox("Frequency", ad.schedule_options())
    start = c2.time_input("Start time", dt.time(6, 0), disabled=freq.startswith(("Every 2", "Continuous")))
    load_type = c3.selectbox("Load type", ad.load_types)
    c4, c5, c6 = st.columns(3)
    policy = c4.selectbox("Schema policy", ["STRICT", "ADD_COLUMNS"],
                          help="STRICT: new source columns fail the load. ADD_COLUMNS: evolve automatically.")
    wm_col, lookback, drop_pct = None, 0, None
    if src == "FINEOS":
        ts_cols = [c["column_name"] for c in schema if c["data_type"] == "TIMESTAMP"] or \
                  [c["column_name"] for c in schema]
        wm_col = c5.selectbox("Watermark column", ts_cols)
        lookback = c6.number_input("Lookback overlap (minutes)", 0, 120, 10)
    elif src == "WORKDAY":
        drop_pct = c5.number_input("Block load if rows drop by more than (%)", 1, 90, 10)
    c7, c8, c9 = st.columns(3)
    requester = c7.text_input("Requested by", "kiran.y")
    owner = c8.text_input("Data owner", f"{src.lower()}-data-team@unum.com")
    classification = c9.selectbox("Classification", ["Internal", "Confidential", "PII"],
                                  help="Internal is pre-approved by Data Governance (rule GOV-01).")
    trigger = scheduler.build_trigger(freq, start)
    st.info("**Upcoming runs:** " + " · ".join(f"{t:%a %d %b %H:%M:%S}" for t in scheduler.preview(trigger)))

    if st.button("🚀 Submit request", type="primary"):
        meta = {**ss.nr_meta, "owner": owner, "classification": classification}
        sched = dict(frequency=freq, trigger=trigger, start_time=start.strftime("%H:%M"), load_type=load_type,
                     watermark_column=wm_col, lookback_minutes=int(lookback), schema_policy=policy,
                     volume_drop_pct=drop_pct)
        rid = workflow.submit(src, obj, requester, meta, schema, sched)
        for k in [k for k in ss if k.startswith("nr_")]:
            del ss[k]
        ss.last_submitted = rid
        st.rerun()

if rid := ss.get("last_submitted"):
    from core import state
    req = state.get_request(rid)
    st.success(f"Request #{rid} submitted — status {ui.badge(req['status'])}")
    st.dataframe(state.approvals(rid), hide_index=True, width="stretch")
    st.caption("Next: open **Approvals** in the sidebar, or **Tracker** to follow the request.")
