"""Match website locations to CRM accounts and turn the differences into proposals.

Pure functions: (locations, accounts) -> list of proposals. No I/O, so it is easy
to test and to re-run. Every proposal carries:
  kind          what sort of change it is
  actions       the exact API calls that approval will make ("$new" = id of the
                account created earlier in the same proposal)
  preconditions field values that must still hold in the CRM at approval time
  evidence      human-readable reasons, shown in the review app
"""
import datetime as dt
import hashlib
import json
import re
from difflib import SequenceMatcher

PARENT_NAME = "Bellhaven Senior Living"
TAG = "bellhaven-sync"

CARE_MAP = {
    "assisted living": "Assisted Living",
    "memory support": "Memory Care",
    "memory care": "Memory Care",
    "short-term rehabilitation & nursing": "Skilled Nursing",
    "skilled nursing": "Skilled Nursing",
    "independent living": "Independent Living",
}

STREET_ABBR = {
    "street": "st", "road": "rd", "avenue": "ave", "av": "ave", "drive": "dr", "lane": "ln",
    "boulevard": "blvd", "pike": "pike", "pk": "pike", "court": "ct", "place": "pl",
    "parkway": "pkwy", "highway": "hwy", "circle": "cir", "terrace": "ter", "square": "sq",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
}
NAME_ABBR = {"rehab": "rehabilitation", "centre": "center", "ctr": "center", "healthcare": "health care", "&": "and"}
NAME_STOP = {"the", "of", "at", "and"}
# words that describe the operator/care type rather than identify the place
GENERIC = {"bellhaven", "harborview", "cedar", "trail", "millstone", "senior", "living", "care", "center",
           "health", "nursing", "rehabilitation", "manor", "commons", "home", "retirement", "campus"}


# ---------- normalisation ----------

def _tokens(s):
    return re.findall(r"[a-z0-9&]+", (s or "").lower())


def norm_street(s):
    return " ".join(STREET_ABBR.get(t, t) for t in _tokens(s))


def norm_name(s):
    out = []
    for t in _tokens(s):
        out += NAME_ABBR.get(t, t).split()
    return " ".join(t for t in out if t not in NAME_STOP)


def name_sim(a, b):
    return SequenceMatcher(None, norm_name(a), norm_name(b)).ratio()


def core_tokens(name):
    return {t for t in norm_name(name).split() if t not in GENERIC}


def care_types(offerings):
    return [CARE_MAP[o.lower()] for o in offerings if o.lower() in CARE_MAP]


def norm_phone(p):
    return re.sub(r"\D", "", p or "")


# ---------- helpers ----------

def is_parent(a):
    return a["name"].endswith("(Parent Account)")


def is_live(a):
    """Accounts that can still be matched: real facilities, not retired by a
    previous decision (Inactive / duplicate / superseded by a CHOW account)."""
    return (not is_parent(a) and a["status"] != "Inactive"
            and not a["duplicate_of_account"] and not a["chow_current_account"])


def has_billing_lock(a):
    """SOP: revenue history AND outstanding AR > 0 -> do not re-parent, CHOW instead."""
    return (a.get("lifetime_revenue") or 0) > 0 and (a.get("outstanding_ar") or 0) > 0


def money(a):
    return f"lifetime_revenue=${a.get('lifetime_revenue', 0):,} · outstanding_ar=${a.get('outstanding_ar', 0):,}"


def note_append(existing, line, today):
    line = f"[{today} {TAG}] {line}"
    return f"{existing}\n{line}" if existing else line


def fingerprint(kind, actions):
    """Stable id for a proposal. Notes are excluded (they contain dates) so the
    same decision is recognised on every daily run."""
    stable = [{k: v for k, v in a.items() if k != "fields"} | {"fields": {k: v for k, v in a.get("fields", {}).items() if k != "note"}}
              for a in actions]
    raw = json.dumps([kind, stable], sort_keys=True)
    return f"{kind}:" + hashlib.sha1(raw.encode()).hexdigest()[:16]


def site_fields(loc):
    cts = care_types(loc["care_offerings"])
    return {
        "name": loc["name"],
        "billing_street": loc["street"],
        "billing_city": loc["city"],
        "billing_state": loc["state"],
        "billing_zip": loc["zip"],
        "care_type": cts[0] if cts else "",
        "phone": loc["phone"],
    }


# ---------- matching ----------

def compare(loc, a):
    """Return (is_match, score, reasons) for one location vs one CRM account."""
    same_state = loc["state"] == a["billing_state"]
    same_city = loc["city"].lower() == (a["billing_city"] or "").lower() and same_state
    same_zip = loc["zip"] == a["billing_zip"]
    same_street = bool(loc["street"]) and norm_street(loc["street"]) == norm_street(a["billing_street"]) and same_state
    ns = name_sim(loc["name"], a["name"])
    same_phone = norm_phone(loc["phone"]) == norm_phone(a["phone"]) and bool(norm_phone(loc["phone"]))

    reasons = []
    if same_street:
        reasons.append(f"street address matches ('{a['billing_street']}' ≈ '{loc['street']}')")
    if same_city:
        reasons.append(f"same city/state ({a['billing_city']}, {a['billing_state']})")
    if same_zip:
        reasons.append(f"same ZIP {a['billing_zip']}")
    reasons.append(f"name similarity {ns:.0%} ('{a['name']}' vs '{loc['name']}')")
    if same_phone:
        reasons.append(f"phone matches {a['phone']}")

    is_match = (same_street and (same_city or same_zip)) or (ns >= 0.9 and same_city)
    score = 2 * same_street + ns + 0.3 * same_city + 0.2 * same_zip + 0.5 * same_phone
    return is_match, score, reasons


def survivor_key(loc, a, bh_id):
    """Which of several CRM records for one location should survive.
    Prefer: already under Bellhaven > has billing history > phone matches site >
    closest name > lowest id (deterministic)."""
    return (a["parent_id"] == bh_id, (a["lifetime_revenue"] or 0) > 0,
            norm_phone(a["phone"]) == norm_phone(loc["phone"]),
            name_sim(loc["name"], a["name"]), [-ord(c) for c in a["account_id"]])


def build_proposals(locations, accounts, today=None):
    today = today or dt.date.today().isoformat()
    by_id = {a["account_id"]: a for a in accounts}
    parents = [a for a in accounts if is_parent(a) and a["name"].startswith(PARENT_NAME)]
    if len(parents) != 1:
        raise RuntimeError(f"Expected exactly one '{PARENT_NAME}' parent account, found {len(parents)}")
    bh = parents[0]["account_id"]
    pname = lambda pid: by_id[pid]["name"].replace(" (Parent Account)", "") if pid in by_id else "(no parent)"
    live = [a for a in accounts if is_live(a)]

    # 1. candidate clusters: assign each live account to its best-matching location
    best = {}
    for a in live:
        for loc in locations:
            ok, score, reasons = compare(loc, a)
            if ok and (a["account_id"] not in best or score > best[a["account_id"]][1]):
                best[a["account_id"]] = (loc["slug"], score, reasons)
    clusters = {loc["slug"]: [] for loc in locations}
    for aid, (slug, score, reasons) in best.items():
        clusters[slug].append((by_id[aid], score, reasons))

    proposals = []

    def add(kind, title, confidence, actions, evidence, loc=None, involved=(), extra_pre=None):
        pre = {}
        for act in actions:
            if act["op"] == "patch":
                cur = by_id[act["account_id"]]
                pre.setdefault(act["account_id"], {}).update({f: cur.get(f, "") for f in act["fields"]})
        for aid, fields in (extra_pre or {}).items():
            pre.setdefault(aid, {}).update(fields)
        proposals.append({
            "key": fingerprint(kind, actions) if actions else f"{kind}:{'|'.join(a['account_id'] for a in involved)}",
            "kind": kind, "title": title, "confidence": confidence,
            "location": loc, "accounts": [dict(a, parent_label=pname(a["parent_id"])) for a in involved],
            "evidence": evidence, "actions": actions, "preconditions": pre,
        })

    # 2. per-location decisions
    for loc in locations:
        cluster = clusters[loc["slug"]]
        src = f"website {loc['url']}"
        if not cluster:
            related = [a for a in live if (core_tokens(a["name"]) & core_tokens(loc["name"])) and a["billing_state"] == loc["state"]
                       or (name_sim(a["name"], loc["name"]) >= 0.9)]
            ev = [f"No CRM account at {loc['street']}, {loc['city']} {loc['state']} {loc['zip']} or with a matching name in {loc['city']}."]
            for r in related:
                ev.append(f"Considered and rejected: '{r['name']}' ({r['billing_street']}, {r['billing_city']} {r['billing_state']}, parent {pname(r['parent_id'])}) — different address/location.")
            fields = site_fields(loc) | {"parent_id": bh, "status": "Active",
                                          "note": note_append("", f"Created from {src}.", today)}
            add("new_account", f"Create account: {loc['name']}", "high" if not related else "medium",
                [{"op": "create", "ref": "new", "fields": fields}], ev, loc, related)
            continue

        cluster.sort(key=lambda t: survivor_key(loc, t[0], bh), reverse=True)
        surv, _, reasons = cluster[0]
        sid = surv["account_id"]
        ev = [f"Matched via: {'; '.join(reasons)}.", f"Current parent: {pname(surv['parent_id'])}. {money(surv)}."]

        # field-level diffs (the website is the source of truth for these)
        target = site_fields(loc)
        diffs = {}
        if surv["name"] != target["name"]:
            diffs["name"] = target["name"]
            kindof = "formatting only" if norm_name(surv["name"]) == norm_name(target["name"]) else "outdated name"
            ev.append(f"Name differs ({kindof}): CRM '{surv['name']}' → website '{target['name']}'.")
        if norm_street(surv["billing_street"]) != norm_street(target["billing_street"]):
            diffs["billing_street"] = target["billing_street"]
            ev.append(f"Street differs: CRM '{surv['billing_street']}' → website '{target['billing_street']}'.")
        for f in ("billing_city", "billing_state", "billing_zip"):
            if (surv[f] or "").lower() != target[f].lower():
                diffs[f] = target[f]
                ev.append(f"{f.replace('billing_', '').title()} differs: CRM '{surv[f]}' → website '{target[f]}'.")
        site_cts = care_types(loc["care_offerings"])
        if site_cts and surv["care_type"] not in site_cts:
            diffs["care_type"] = site_cts[0]
            ev.append(f"Care type: CRM '{surv['care_type']}' not offered per website ({', '.join(loc['care_offerings'])}).")

        if surv["parent_id"] != bh:
            if has_billing_lock(surv):
                ev.append("SOP: account has revenue history AND outstanding AR > 0 → keep old account untouched, "
                          "create a new account under Bellhaven and point the old one at it via chow_current_account.")
                new_fields = target | {"parent_id": bh, "status": "Active", "note": note_append(
                    "", f"CHOW successor of {sid} ('{surv['name']}', formerly under {pname(surv['parent_id'])}). Source: {src}.", today)}
                add("chow", f"CHOW: {loc['name']} ({pname(surv['parent_id'])} → Bellhaven)", "high",
                    [{"op": "create", "ref": "new", "fields": new_fields},
                     {"op": "patch", "account_id": sid, "fields": {"chow_current_account": "$new"}}],
                    ev, loc, [surv],
                    extra_pre={sid: {"parent_id": surv["parent_id"], "lifetime_revenue": surv["lifetime_revenue"],
                                     "outstanding_ar": surv["outstanding_ar"]}})
            else:
                ev.append("SOP: no revenue history or no outstanding AR → re-parent the existing account directly.")
                fields = diffs | {"parent_id": bh, "note": note_append(
                    surv["note"], f"Re-parented from {pname(surv['parent_id'])} to Bellhaven per {src}.", today)}
                add("reparent", f"Re-parent: {surv['name']} → Bellhaven" + (f" (and rename to '{loc['name']}')" if "name" in diffs else ""),
                    "high", [{"op": "patch", "account_id": sid, "fields": fields}], ev, loc, [surv],
                    extra_pre={sid: {"lifetime_revenue": surv["lifetime_revenue"], "outstanding_ar": surv["outstanding_ar"]}})
        elif diffs:
            fields = diffs | {"note": note_append(surv["note"], f"Updated {', '.join(diffs)} per {src}.", today)}
            substantive = any(k != "name" for k in diffs) or norm_name(surv["name"]) != norm_name(loc["name"])
            add("update", f"Update: {surv['name']}" + (f" → '{loc['name']}'" if "name" in diffs else ""),
                "high" if substantive else "medium", [{"op": "patch", "account_id": sid, "fields": fields}], ev, loc, [surv])
        else:
            add("match", f"Confident match: {loc['name']}", "high", [], ev, loc, [surv])

        # duplicates: every other live record of this same location
        for dup, _, dreasons in cluster[1:]:
            dev = [f"Same facility as surviving account {sid} ('{surv['name']}'): {'; '.join(dreasons)}.",
                   f"This record: parent {pname(dup['parent_id'])}. {money(dup)}.",
                   f"Survivor chosen because: {'already under Bellhaven' if surv['parent_id'] == bh else 'best match (billing history / phone / name)'}."]
            fields = {"duplicate_of_account": sid, "status": "Inactive",
                      "note": note_append(dup["note"], f"Duplicate of {sid} ('{loc['name']}', {src}).", today)}
            add("duplicate", f"Duplicate: {dup['name']} → {loc['name']}", "high",
                [{"op": "patch", "account_id": dup["account_id"], "fields": fields}], dev, loc, [dup, surv])

    # 3. Bellhaven children that are no longer on the website
    matched = set(best)
    for a in live:
        if a["parent_id"] != bh or a["account_id"] in matched:
            continue
        # did someone else pick it up? (another live account at the same street address)
        other = [o for o in live if o["account_id"] != a["account_id"] and o["parent_id"] not in ("", bh)
                 and norm_street(o["billing_street"]) == norm_street(a["billing_street"])
                 and o["billing_state"] == a["billing_state"] and o["billing_zip"] == a["billing_zip"]]
        ev = [f"Listed under Bellhaven in CRM but not found on the Bellhaven website (directory, homepage, about) as of {today}.",
              money(a) + "."]
        if other:
            o = other[0]
            ev.append(f"Another account exists at the same address under {pname(o['parent_id'])}: '{o['name']}' ({o['account_id']}) "
                      f"→ facility appears to have changed ownership.")
            if has_billing_lock(a):
                ev.append("SOP: revenue history AND outstanding AR > 0 → keep this account exactly as is and set "
                          "chow_current_account to the new owner's existing account (no new account needed).")
                add("chow", f"CHOW (sold): {a['name']} → {pname(o['parent_id'])}", "high",
                    [{"op": "patch", "account_id": a["account_id"], "fields": {"chow_current_account": o["account_id"]}}],
                    ev, None, [a, o], extra_pre={a["account_id"]: {"lifetime_revenue": a["lifetime_revenue"], "outstanding_ar": a["outstanding_ar"]},
                                                 o["account_id"]: {"parent_id": o["parent_id"]}})
            else:
                ev.append("No billing lock → retire this record as a duplicate of the new owner's account.")
                add("duplicate", f"Duplicate (sold): {a['name']} → {o['name']}", "medium",
                    [{"op": "patch", "account_id": a["account_id"], "fields": {
                        "duplicate_of_account": o["account_id"], "status": "Inactive",
                        "note": note_append(a["note"], f"Facility now under {pname(o['parent_id'])} as {o['account_id']}.", today)}}],
                    ev, None, [a, o])
            continue
        if a["status"] == "Needs Review":
            continue
        ev.append("No other CRM account shares its address, so the new owner is unknown. Flagging for a human "
                  "rather than guessing a parent or deactivating (could also be a website omission).")
        add("not_on_site", f"Not on website: {a['name']}", "medium",
            [{"op": "patch", "account_id": a["account_id"], "fields": {
                "status": "Needs Review",
                "note": note_append(a["note"], "No longer listed on the Bellhaven website; verify current owner.", today)}}],
            ev, None, [a])
    return proposals
