import datetime as dt
import random

import pandas as pd
import ui
import streamlit as st

from core import rules, scheduler, state, warehouse as wh, workflow
from core.adapters import ADAPTERS
from core.schema import TYPES

ss = st.session_state
ui.head("Requester · New request", "New onboarding request",
        "Choose an object from the catalog, confirm the detected schema, set the schedule and submit for approval.")

# ---- confirmation after submit
if rid := ss.get("nr_submitted"):
    req = state.get_request(rid)
    with st.container(border=True):
        ui.section(f"Request #{rid} submitted · {req['source']}.{req['object']}")
        st.markdown(ui.pill(req["status"]), unsafe_allow_html=True)
        ui.journey(req["status"])
        st.dataframe(pd.DataFrame(state.approvals(rid))[["role", "status", "rule"]], hide_index=True,
                     width="stretch")
        c1, c2, c3 = st.columns([1.3, 1, 3])
        if c1.button("Switch to Approver → review", type="primary", icon=":material/fact_check:"):
            ss.pop("nr_submitted")
            ui.goto("approvals", role="Approver")
        if c2.button("New request", icon=":material/add:"):
            ss.pop("nr_submitted")
            st.rerun()
    st.stop()

src = st.segmented_control("Source system", list(ADAPTERS), default="FINEOS",
                           format_func=lambda s: ADAPTERS[s].label) or "FINEOS"
ad = ADAPTERS[src]
if ss.get("nr_src") != src:
    for k in [k for k in ss if k.startswith("nr_")]:
        del ss[k]
    ss.nr_src = src
step = ss.get("nr_step", 0)
ui.stepper(["Catalog", "Schema", "Schedule & target", "Submit"], step)

# ---- Step 1: catalog
with st.container(border=True):
    ui.section("1 · API catalog" if src == "FINEOS" else "1 · Source catalog")
    try:
        catalog = ad.discover()
    except Exception as e:
        st.error(f"Source not reachable — is the mock API running? ({e})")
        st.stop()
    cat = pd.DataFrame(catalog)
    cat["status"] = cat.apply(lambda r: "Live" if r["onboarded"] else ("Available" if r["available"]
                                                                       else "No API yet"), axis=1)
    st.dataframe(cat.drop(columns=["available", "onboarded"], errors="ignore"), hide_index=True, width="stretch")
    obj = st.selectbox("Object to onboard", [c["name"] for c in catalog],
                       format_func=lambda n: next(f"{c['name']} — {c['description']}" for c in catalog
                                                  if c["name"] == n))
    item = next(c for c in catalog if c["name"] == obj)
    if ss.get("nr_obj") not in (None, obj):
        for k in ("nr_df", "nr_meta", "nr_schema", "nr_step"):
            ss.pop(k, None)
        step = 0
    if not item.get("available", True):
        st.warning("No async API exists for this object yet — this is the one build task for the FINEOS team.")
        if st.button("Raise API build request to FINEOS team"):
            st.success(f"Ticket FINEOS-API-{random.randint(1000, 9999)} raised with the object details attached.")
        st.stop()
    if item["onboarded"]:
        st.info("This object is already live. To add columns, use **Schema change request**.")
        if st.button("Go to schema change request", icon=":material/schema:"):
            ui.goto("change", nc_obj=f"{src}:{obj}")
        st.stop()
    if (open_id := state.open_request_for(src, obj)):
        st.warning(f"Request #{open_id} for this object is already in progress.")
        st.stop()
    if st.button("Fetch sample & detect schema", type="primary", icon=":material/travel_explore:"):
        with st.spinner("Calling source (async: submit → poll → download)…"):
            df, meta = ad.sample(obj)
        ss.update(nr_obj=obj, nr_df=df, nr_meta=meta, nr_schema=ad.propose_schema(obj, df, meta), nr_step=1)
        st.rerun()

# ---- Step 2: schema
if step >= 1:
    with st.container(border=True):
        ui.section("2 · Schema details")
        meta, df = ss.nr_meta, ss.nr_df
        st.markdown('<div class="kv">' + " · ".join(f"<b>{k}</b> {v}" for k, v in meta.items()
                                                    if k != "description") + "</div>", unsafe_allow_html=True)
        with st.expander(f"Sample data · {len(df)} rows"):
            st.dataframe(df.head(25), width="stretch")
        edited = st.data_editor(
            pd.DataFrame(ss.nr_schema), hide_index=True, width="stretch", key=f"editor_{src}_{ss.nr_obj}",
            disabled=["column_name", "ordinal", "sample_value"] + (["data_type", "is_pk", "is_nullable"] if step >= 2
                                                                  else []),
            column_config={"data_type": st.column_config.SelectboxColumn("Data type", options=TYPES, required=True),
                           "column_name": "Column", "is_pk": st.column_config.CheckboxColumn("Primary key"),
                           "is_nullable": st.column_config.CheckboxColumn("Nullable"), "ordinal": "#",
                           "sample_value": "Sample"})
        if step == 1:
            if st.button("Approve schema", type="primary", icon=":material/check_circle:"):
                if not edited["is_pk"].any():
                    st.error("Mark at least one primary key column.")
                else:
                    ss.nr_schema, ss.nr_step = edited.to_dict("records"), 2
                    st.rerun()
        else:
            st.success(f"Schema approved · {len(ss.nr_schema)} columns · primary key "
                       f"{', '.join(c['column_name'] for c in ss.nr_schema if c['is_pk'])}")

# ---- Step 3: schedule + target
if step >= 2:
    with st.container(border=True):
        ui.section("3 · Schedule, load settings and target")
        schema = ss.nr_schema
        c1, c2, c3 = st.columns(3)
        freq = c1.selectbox("Frequency", ad.schedule_options())
        start = c2.time_input("Start time", dt.time(6, 0), disabled=freq.startswith(("Every 2", "Continuous")))
        load_type = c3.selectbox("Load type", ad.load_types)
        c4, c5, c6 = st.columns(3)
        policy = c4.selectbox("Schema drift policy", ["STRICT", "ADD_COLUMNS"],
                              help="STRICT: new source columns stop the load until a schema change is approved. "
                                   "ADD_COLUMNS: evolve automatically.")
        wm_col, lookback, drop_pct = None, 0, None
        if src == "FINEOS":
            ts_cols = [c["column_name"] for c in schema if c["data_type"] == "TIMESTAMP"] or \
                      [c["column_name"] for c in schema]
            wm_col = c5.selectbox("Watermark column", ts_cols)
            lookback = c6.number_input("Lookback overlap (minutes)", 0, 120, 10)
        elif src == "WORKDAY":
            drop_pct = c5.number_input("Block load if rows drop by more than (%)", 1, 90, 10)

        existing = [s for s in wh.df("SELECT schema_name FROM information_schema.schemata WHERE catalog_name = "
                                     "current_database() AND schema_name NOT IN ('main','ctl','stg','ofl',"
                                     "'information_schema','pg_catalog')")["schema_name"]]
        c7, c8 = st.columns(2)
        choice = c7.selectbox("Target schema", sorted(set(existing) | {"raw"}) + ["➕ Create new schema"])
        new_schema = choice.startswith("➕")
        target = c8.text_input("New schema name", f"raw_{src.lower()}", disabled=not new_schema) if new_schema \
            else choice
        if new_schema:
            st.caption("A new schema needs Platform Architecture + Data Governance approval (rule SCH-01). "
                       "The PR will include its CREATE SCHEMA script.")
        c9, c10 = st.columns(2)
        owner = c9.text_input("Data owner", f"{src.lower()}-data-team@unum.com")
        classification = c10.selectbox("Classification", ["Internal", "Confidential", "PII"])
        trigger = scheduler.build_trigger(freq, start)
        st.info("**Upcoming runs:** " + " · ".join(f"{t:%a %d %b %H:%M}" for t in scheduler.preview(trigger)) +
                f"  ·  **Control-M:** generated as jobs-as-code in the PR")

    # ---- Step 4: review & submit
    with st.container(border=True):
        ui.section("4 · Review & submit")
        meta = {**ss.nr_meta, "owner": owner, "classification": classification,
                "target_schema": target.strip().lower(), "new_schema": new_schema}
        routes = rules.route(src, meta)
        st.markdown(f'<div class="kv"><b>Object</b> {src}.{obj} → {meta["target_schema"]}.{ad.key(obj)} · '
                    f'<b>Schedule</b> {freq} · <b>Policy</b> {policy}</div>', unsafe_allow_html=True)
        st.markdown("**Approvals this request will need**")
        st.dataframe(pd.DataFrame(routes)[["role", "status", "rule"]], hide_index=True, width="stretch")
        if st.button("Submit for approval", type="primary", icon=":material/send:"):
            sched = dict(frequency=freq, trigger=trigger, start_time=start.strftime("%H:%M"), load_type=load_type,
                         watermark_column=wm_col, lookback_minutes=int(lookback), schema_policy=policy,
                         volume_drop_pct=drop_pct)
            try:
                rid = workflow.submit(src, obj, ss.get("user", "requester"), meta, schema, sched)
            except ValueError as e:
                st.error(str(e))
                st.stop()
            for k in [k for k in ss if k.startswith("nr_")]:
                del ss[k]
            ss.nr_submitted = rid
            st.rerun()
