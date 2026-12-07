"""SQLite state: runs and proposals. This is what makes daily re-runs safe:
a proposal's key is a fingerprint of the change it would make, so once a key is
approved/rejected it is never queued again."""
import datetime as dt
import json
import sqlite3

from config import DB_PATH

DECIDED = ("approved", "rejected", "applied", "failed", "stale")

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, finished_at TEXT,
  n_locations INTEGER, n_accounts INTEGER, n_new INTEGER, n_skipped_decided INTEGER, summary TEXT);
CREATE TABLE IF NOT EXISTS proposals (
  key TEXT PRIMARY KEY, kind TEXT, title TEXT, confidence TEXT, payload TEXT,
  status TEXT,              -- pending | info | approved | rejected | applied | failed | stale | superseded
  first_run INTEGER, last_run INTEGER, created_at TEXT, decided_at TEXT,
  reviewer_comment TEXT, result TEXT);
"""


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def connect(path=DB_PATH):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def start_run(db):
    cur = db.execute("INSERT INTO runs (started_at) VALUES (?)", (now(),))
    db.commit()
    return cur.lastrowid


def upsert_proposals(db, run_id, proposals):
    """Insert new proposals, refresh evidence on still-pending ones, never touch decided ones."""
    new = skipped = 0
    seen = set()
    for p in proposals:
        seen.add(p["key"])
        row = db.execute("SELECT status FROM proposals WHERE key=?", (p["key"],)).fetchone()
        status = "info" if not p["actions"] else "pending"
        if row is None:
            db.execute("INSERT INTO proposals (key, kind, title, confidence, payload, status, first_run, last_run, created_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?)",
                       (p["key"], p["kind"], p["title"], p["confidence"], json.dumps(p), status, run_id, run_id, now()))
            new += status == "pending"
        elif row["status"] in DECIDED:
            skipped += 1
        else:
            db.execute("UPDATE proposals SET payload=?, title=?, confidence=?, last_run=?, status=? WHERE key=?",
                       (json.dumps(p), p["title"], p["confidence"], run_id, status, p["key"]))
    # pending items the pipeline no longer produces (CRM fixed elsewhere, site changed) must not be approvable
    for r in db.execute("SELECT key FROM proposals WHERE status IN ('pending','info')").fetchall():
        if r["key"] not in seen:
            db.execute("UPDATE proposals SET status='superseded' WHERE key=?", (r["key"],))
    db.commit()
    return new, skipped


def finish_run(db, run_id, n_loc, n_acc, n_new, n_skipped, summary):
    db.execute("UPDATE runs SET finished_at=?, n_locations=?, n_accounts=?, n_new=?, n_skipped_decided=?, summary=? WHERE id=?",
               (now(), n_loc, n_acc, n_new, n_skipped, json.dumps(summary), run_id))
    db.commit()


def get(db, key):
    r = db.execute("SELECT * FROM proposals WHERE key=?", (key,)).fetchone()
    return _row(r) if r else None


def list_(db, statuses):
    q = f"SELECT * FROM proposals WHERE status IN ({','.join('?' * len(statuses))}) ORDER BY kind, title"
    return [_row(r) for r in db.execute(q, statuses).fetchall()]


def set_status(db, key, status, comment=None, result=None):
    db.execute("UPDATE proposals SET status=?, decided_at=?, reviewer_comment=COALESCE(?, reviewer_comment), result=? WHERE key=?",
               (status, now(), comment, json.dumps(result) if result is not None else None, key))
    db.commit()


def _row(r):
    d = dict(r)
    d["payload"] = json.loads(d["payload"])
    d["result"] = json.loads(d["result"]) if d["result"] else None
    return d
