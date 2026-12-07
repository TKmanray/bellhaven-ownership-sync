"""Execute an approved proposal against the CRM. Only ever called from the review app."""


def apply(crm, proposal):
    """Returns (status, result). status is 'applied', 'stale' or 'failed'."""
    # 1. optimistic concurrency: the CRM must still look the way it did when we proposed
    drift = []
    for aid, expected in proposal["preconditions"].items():
        cur = crm.get(aid)
        for f, v in expected.items():
            if cur.get(f) != v:
                drift.append(f"{aid}.{f}: expected {v!r}, now {cur.get(f)!r}")
    if drift:
        return "stale", {"error": "CRM changed since this was proposed; re-run the pipeline.", "drift": drift}

    # 2. run actions in order; '$new' refers to the account created earlier in this proposal
    refs, log = {}, []
    sub = lambda v: refs.get(v[1:], v) if isinstance(v, str) and v.startswith("$") else v
    try:
        for act in proposal["actions"]:
            fields = {k: sub(v) for k, v in act["fields"].items()}
            if act["op"] == "create":
                acc = crm.create(fields)
                new_id = acc.get("account_id") or acc.get("id") or (acc.get("data") or {}).get("account_id")
                if not new_id:
                    raise RuntimeError(f"create returned no account id: {acc}")
                refs[act["ref"]] = new_id
                log.append({"op": "create", "account_id": new_id, "fields": fields})
            elif act["op"] == "patch":
                crm.patch(act["account_id"], fields)
                log.append({"op": "patch", "account_id": act["account_id"], "fields": fields})
    except Exception as e:  # partial application is recorded so a human can finish it
        return "failed", {"error": str(e), "completed": log}
    return "applied", {"completed": log}
