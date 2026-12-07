"""Daily job: scrape -> read CRM -> match -> queue proposals. Never writes to the CRM.

    BH_API_TOKEN=... python pipeline.py
"""
import json
import os
from collections import Counter

import store
from crm import CRM
from matcher import build_proposals
from scraper import scrape


def run():
    db = store.connect()
    run_id = store.start_run(db)
    locations = scrape()
    if len(locations) < 10:  # guard: a broken scrape must not flag the whole portfolio as "not on website"
        raise SystemExit(f"Only {len(locations)} locations scraped; refusing to generate proposals.")
    accounts = CRM().all_accounts()
    proposals = build_proposals(locations, accounts)
    new, skipped = store.upsert_proposals(db, run_id, proposals)
    summary = dict(Counter(p["kind"] for p in proposals))
    store.finish_run(db, run_id, len(locations), len(accounts), new, skipped, summary)

    snap_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "snapshots")
    os.makedirs(snap_dir, exist_ok=True)
    with open(os.path.join(snap_dir, f"run_{run_id}.json"), "w") as f:
        json.dump({"locations": locations, "accounts": accounts}, f, indent=1)

    print(f"run {run_id}: {len(locations)} locations, {len(accounts)} CRM accounts")
    print(f"  findings by kind: {summary}")
    print(f"  {new} new proposals queued for review, {skipped} already decided (not re-proposed)")


if __name__ == "__main__":
    run()
