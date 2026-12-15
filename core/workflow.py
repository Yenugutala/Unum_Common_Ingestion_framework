"""Request lifecycle: submit → parallel approvals → PR → merge → publish → live."""
from . import repo, rules, scheduler, state
from .adapters import ADAPTERS

APPROVED = ("APPROVED", "AUTO_APPROVED")


def submit(source, obj, requester, meta, schema, schedule, request_type="ONBOARD"):
    if (open_id := state.open_request_for(source, obj)):
        raise ValueError(f"Request #{open_id} for {source}.{obj} is still in progress")
    rid = state.create_request(source, obj, requester, meta, schema, schedule, request_type)
    routes = rules.route(source, meta, request_type)
    state.set_approvals(rid, routes)
    for r in routes:
        if r["status"] == "AUTO_APPROVED":
            state.add_event(rid, "AUTO_APPROVED", f"{r['role']} — {r['rule']}")
    waiting = [r["role"] for r in routes if r["status"] == "PENDING"]
    state.set_status(rid, "PENDING_APPROVAL", f"Waiting for: {', '.join(waiting)}" if waiting
                     else "All approvals satisfied by pre-approval rules")
    _advance(rid)
    return rid


def decide(rid, role, approve, comment, who):
    state.decide(rid, role, "APPROVED" if approve else "REJECTED", comment)
    state.add_event(rid, "APPROVED" if approve else "REJECTED", f"{role} ({who}): {comment or 'no comment'}")
    if not approve:
        state.set_status(rid, "REJECTED", f"Rejected by {role}")
        return
    _advance(rid)


def _advance(rid):
    if all(a["status"] in APPROVED for a in state.approvals(rid)):
        state.set_status(rid, "APPROVED", "All approvals in place — raising pull request")
        open_pr(rid)


def open_pr(rid):
    req = state.get_request(rid)
    ad = ADAPTERS[req["source"]]
    files = ad.files(req)
    change = req["request_type"] == "SCHEMA_CHANGE"
    branch = f"{'schema-change' if change else 'onboard'}/{req['source']}-{req['object']}-r{rid}".lower()
    title = (f"Add columns {', '.join(c['column_name'] for c in req['meta']['new_columns'])} to "
             f"{req['source']}.{req['object']} (request #{rid})" if change
             else f"Onboard {req['source']}.{req['object']} (request #{rid})")
    body = "\n".join([f"Requested by {req['requester']}", "Approvals:"] +
                     [f"- {a['role']}: {a['status']} ({a['rule']})" for a in state.approvals(rid)])
    try:
        number, url, diff = repo.open_pr(branch, files, title, body)
    except Exception as e:
        state.set_status(rid, "PR_FAILED", f"Could not open PR: {e}")
        return None
    pr_id = state.create_pr(rid, number, branch, title, url, list(files), diff)
    state.set_status(rid, "PR_OPEN", f"PR #{number or pr_id} opened on branch {branch}" + (f" — {url}" if url else ""))
    return pr_id


def merge_pr(pr_id, who):
    pr = state.get_pr(pr_id)
    sha = repo.merge(pr["branch"], pr["title"], pr["number"])
    state.update_pr(pr_id, status="MERGED", merged_at=state.now())
    state.set_status(pr["request_id"], "MERGED", f"PR #{pr['number'] or pr_id} approved by {who} and merged to main ({sha})")
    return publish(pr["request_id"])


def publish(rid):
    req = state.get_request(rid)
    ad = ADAPTERS[req["source"]]
    key = ad.key(req["object"])
    try:
        steps = ad.publish(req)
        for s in steps:
            state.add_event(rid, "PUBLISHING", s)
        if req["request_type"] == "ONBOARD":
            scheduler.register(key, req["schedule_json"]["trigger"])
        nxt = scheduler.next_run(key)
        if nxt:
            state.add_event(rid, "PUBLISHING", f"Next scheduled run {nxt:%Y-%m-%d %H:%M:%S}")
        first = ad.run(key)
        state.set_status(rid, "LIVE", f"First load: {first}")
        return steps + [f"First load: {first}"]
    except Exception as e:
        state.set_status(rid, "PUBLISH_FAILED", str(e)[:500])
        raise
