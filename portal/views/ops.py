import json

import ui
import streamlit as st

from core import broker, controlm, repo, rules, loaders, scheduler, state, warehouse as wh
from core.adapters import ADAPTERS, run_object
from mock_sources import navalink

ui.head("Platform · Operations", "Operations",
        "One run log, one set of checks and alerts for every source. Simulate source behaviour and failures here.")

with st.container(border=True):
    c1, c2 = st.columns([2, 3])
    on = c1.toggle("Pre-approval rules", value=rules.preapproval_enabled(),
                   help="When on, routine requests (Internal data, small dbo tables, Workday pattern) skip review.")
    if on != rules.preapproval_enabled():
        state.set_setting("preapproval", "on" if on else "off")
        st.rerun()
    c2.markdown('<div class="muted">Off for the demo so every request goes through the approval queue. Turn on to '
                'show how agreed rules remove routine approvals.</div>', unsafe_allow_html=True)

reg = wh.df("SELECT * FROM ctl.source_registry WHERE active ORDER BY source_system, object_name")
if reg.empty:
    st.info("No live objects yet — publish a request first.")
    st.stop()

last = wh.df("SELECT object_key, status, started_at FROM ctl.run_log QUALIFY ROW_NUMBER() OVER "
             "(PARTITION BY object_key ORDER BY started_at DESC) = 1").set_index("object_key")
wm = wh.df("SELECT object_key, last_hwm, updated_at FROM ctl.watermark").set_index("object_key")
rows = []
for r in reg.itertuples():
    lr = last.loc[r.object_key] if r.object_key in last.index else None
    nxt = scheduler.next_run(r.object_key)
    rows.append({"Object": r.object_key, "Pattern": r.pattern, "Policy": r.schema_policy,
                 "Last run": ui.STATUS.get(lr.status, (lr.status,))[0] if lr is not None else "-",
                 "Last run at": lr.started_at if lr is not None else None,
                 "Watermark": wm.loc[r.object_key].last_hwm if r.object_key in wm.index else None,
                 "Next run": f"{nxt:%H:%M:%S}" if nxt else "paused",
                 "Next-run scenario": state.peek_scenario(r.object_key)})
with st.container(border=True):
    ui.section("Live objects")
    st.dataframe(rows, hide_index=True, width="stretch")

tabs = st.tabs(["Run & simulate", "Run log", "Data quality", "Alerts", "Quarantine & sweeper", "Control-M",
                "Data browser"])

with tabs[0]:
    key = st.selectbox("Object", list(reg.object_key))
    r = reg.set_index("object_key").loc[key]
    ad = ADAPTERS[r.source_system]
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Run**")
        if st.button("▶️ Run now", type="primary"):
            with st.spinner("Running…"):
                st.session_state.ops_msg = f"{key}: {run_object(key)}"
            st.rerun()
        paused = st.toggle("Pause schedule", value=scheduler.next_run(key) is None)
        if paused != (scheduler.next_run(key) is None):
            scheduler.pause(key, paused)
            st.rerun()
        new_policy = st.selectbox("Schema policy (demo shortcut — normally a PR)", ["STRICT", "ADD_COLUMNS"],
                                  index=["STRICT", "ADD_COLUMNS"].index(r.schema_policy))
        if new_policy != r.schema_policy:
            wh.run("UPDATE ctl.source_registry SET schema_policy=? WHERE object_key=?", [new_policy, key])
            st.rerun()
    with c2:
        if r.pattern == "CDC_KAFKA":
            table = r.object_name
            st.markdown("**Simulate source activity (SQL Server → CDC → topic)**")
            n = st.slider("Changes", 1, 50, 10)
            if st.button("Generate inserts / updates / deletes"):
                st.session_state.ops_msg = f"Emitted CDC events: {navalink.generate_changes(table, n)}"
                st.rerun()
            if st.button("Add a column in the source (RISK_SCORE)"):
                navalink.add_column(table)
                navalink.generate_changes(table, 3)
                st.session_state.ops_msg = "Column added in source; new events carry RISK_SCORE"
                st.rerun()
            if st.button("Send a corrupt message"):
                navalink.send_poison(table)
                st.session_state.ops_msg = "Corrupt message produced — next poll routes it to the DLQ"
                st.rerun()
            topic = json.loads(r.config)["kafka"]["topic"]
            off = wh.one("SELECT next_offset FROM ctl.kafka_offsets WHERE topic=?", [topic])
            lag = broker.size(topic) - (off[0] if off else 0)
            pk = r.primary_keys.split(",")[0]
            st.metric("Consumer lag (messages)", lag)
            st.metric("Reconciliation: source rows vs RAW current rows",
                      f"{navalink.row_count(table)} vs {loaders.current_state_count(key, pk)}")
            st.caption(f"DLQ `{loaders.DLQ}` holds {broker.size(loaders.DLQ)} message(s)")
        else:
            st.markdown("**Inject a scenario into the next run**")
            sc = st.selectbox("Scenario", ad.scenarios, help="Applied once, on the next run only")
            b1, b2 = st.columns(2)
            if b1.button("Set for next run"):
                state.set_scenario(key, sc)
                st.rerun()
            if b2.button("Set & run now"):
                state.set_scenario(key, sc)
                with st.spinner("Running…"):
                    st.session_state.ops_msg = f"{key} [{sc}]: {run_object(key)}"
                st.rerun()
    if msg := st.session_state.pop("ops_msg", None):
        st.success(msg)

with tabs[1]:
    st.dataframe(wh.df("SELECT batch_id, object_key, status, source_rows, loaded_rows, inserted, updated, deleted, "
                       "error_message, window_from, window_to, started_at, ended_at FROM ctl.run_log "
                       "ORDER BY started_at DESC LIMIT 200"), hide_index=True, width="stretch")

with tabs[2]:
    st.dataframe(wh.df("SELECT checked_at, batch_id, object_key, check_name, column_name, result, detail "
                       "FROM ctl.dq_result ORDER BY checked_at DESC LIMIT 300"), hide_index=True,
                 width="stretch")

with tabs[3]:
    st.dataframe(wh.df("SELECT ts, object_key, severity, message FROM ctl.alerts ORDER BY ts DESC LIMIT 200"),
                 hide_index=True, width="stretch")

with tabs[4]:
    q = wh.df("SELECT batch_id, object_key, status, error_message, file_path FROM ctl.run_log "
              "WHERE file_path LIKE '%quarantine%' AND status LIKE 'FAILED%' ORDER BY started_at DESC")
    st.markdown("**Quarantined batches** — fix the config (or policy), then replay. The watermark never moved, "
                "so nothing is lost.")
    st.dataframe(q, hide_index=True, width="stretch")
    if len(q):
        b = st.selectbox("Batch to replay", q.batch_id)
        if st.button("♻️ Replay batch"):
            st.session_state.ops_msg = f"{b}: {loaders.replay(b)}"
            st.rerun()
    st.markdown("**Stuck batches** (status EXTRACTED — e.g. container died after upload)")
    st.dataframe(wh.df("SELECT batch_id, object_key, started_at FROM ctl.run_log WHERE status='EXTRACTED'"),
                 hide_index=True, width="stretch")
    if st.button("🧹 Run sweeper"):
        st.session_state.ops_msg = f"Sweeper: {loaders.load_pending(0) or 'nothing pending'}"
        st.rerun()

with tabs[5]:
    st.markdown('<div class="muted">Jobs-as-code generated in each PR and deployed through the Control-M Automation '
                'API on merge. The portal scheduler runs them in this demo.</div>', unsafe_allow_html=True)
    for path in repo.list_main("controlm/"):
        with st.expander(path, expanded=True):
            st.code(repo.read_main(path), language="json")
    st.caption(controlm.__doc__)

with tabs[6]:
    tables = wh.df("SELECT table_schema || '.' || table_name AS t FROM information_schema.tables "
                   "WHERE table_schema NOT IN ('information_schema','pg_catalog','main') ORDER BY 1")["t"].tolist()
    t = st.selectbox("Table", tables)
    st.caption(f"{wh.one(f'SELECT COUNT(*) FROM {t}')[0]} rows")
    st.dataframe(wh.df(f"SELECT * FROM {t} ORDER BY _ingest_ts DESC LIMIT 200" if "_ingest_ts" in wh.columns(*t.split("."))
                       else f"SELECT * FROM {t} LIMIT 200"), hide_index=True, width="stretch")
