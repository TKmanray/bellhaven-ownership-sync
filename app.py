"""Local review app.   BH_API_TOKEN=... python app.py   ->  http://localhost:5050"""
from flask import Flask, redirect, render_template_string, request, url_for, flash

import applier
import pipeline
import store
from config import SITE_BASE, API_TOKEN
from crm import CRM

app = Flask(__name__)
app.secret_key = "local-review"
CRM_URL = f"{SITE_BASE}/crm/{API_TOKEN}/accounts"

TABS = {
    "pending": ("Needs decision", ["pending"]),
    "applied": ("Applied", ["applied"]),
    "rejected": ("Rejected", ["rejected"]),
    "problems": ("Stale / failed", ["stale", "failed", "superseded"]),
    "info": ("Confident matches (no change)", ["info"]),
}
KIND_LABEL = {"match": "Confident match", "update": "Field fix", "reparent": "Re-parent", "chow": "CHOW (SOP)",
              "duplicate": "Duplicate", "new_account": "New account", "not_on_site": "Not on website"}
FIELDS = ["name", "parent_id", "status", "billing_street", "billing_city", "billing_state", "billing_zip",
          "care_type", "phone", "chow_current_account", "duplicate_of_account", "note"]

PAGE = """
<!doctype html><html><head><meta charset="utf-8"><title>Bellhaven CRM review</title>
<style>
 body{font:14px -apple-system,system-ui,sans-serif;margin:0;background:#f5f5f2;color:#222}
 header{background:#2E5D50;color:#fff;padding:14px 24px;display:flex;justify-content:space-between;align-items:center}
 header form button{background:#C9A227;border:0;padding:8px 14px;border-radius:4px;font-weight:600;cursor:pointer}
 .wrap{max-width:1100px;margin:0 auto;padding:16px 24px}
 .tabs a{margin-right:14px;text-decoration:none;color:#2E5D50;padding:6px 0;display:inline-block}
 .tabs a.on{font-weight:700;border-bottom:2px solid #2E5D50}
 .flash{background:#fff8dc;border-left:4px solid #C9A227;padding:10px 14px;margin:10px 0;white-space:pre-wrap}
 .card{background:#fff;border:1px solid #ddd;border-radius:6px;padding:14px 18px;margin:14px 0}
 .card h3{margin:0 0 6px;font-size:16px}
 .tag{display:inline-block;font-size:11px;padding:2px 8px;border-radius:10px;margin-right:6px;background:#e7efe9;color:#2E5D50}
 .tag.chow{background:#fde2e2;color:#9b1c1c}.tag.duplicate{background:#ece4f7;color:#5b2a86}
 .tag.new_account{background:#e0ecff;color:#1d4ed8}.tag.not_on_site{background:#fff1d6;color:#8a5a00}
 .tag.medium{background:#fff1d6;color:#8a5a00}.tag.low{background:#fde2e2;color:#9b1c1c}
 ul.ev{margin:8px 0;padding-left:18px;color:#444} ul.ev li{margin:2px 0}
 table{border-collapse:collapse;width:100%;margin:8px 0;font-size:13px}
 td,th{border:1px solid #e3e3e3;padding:4px 8px;text-align:left;vertical-align:top}
 th{background:#fafafa} td.chg{background:#eaf7ea;font-weight:600} td.old{color:#999;text-decoration:line-through}
 .src{font-size:12px;color:#666} .src a{color:#2E5D50}
 .actions{display:flex;gap:8px;align-items:center;margin-top:8px}
 .actions input{flex:1;padding:6px;border:1px solid #ccc;border-radius:4px}
 .actions button{padding:7px 16px;border:0;border-radius:4px;cursor:pointer;font-weight:600;color:#fff}
 .ok{background:#2E7D32}.no{background:#B71C1C}
 pre{background:#f7f7f7;padding:8px;font-size:12px;overflow:auto}
</style></head><body>
<header><div><b>Bellhaven ownership sync</b> · review queue
 {% if last_run %}<span style="opacity:.8;font-size:12px"> · last run #{{last_run.id}} at {{last_run.finished_at}}: {{last_run.n_locations}} locations, {{last_run.n_accounts}} accounts</span>{% endif %}</div>
 <form method="post" action="{{url_for('run')}}"><button>Run pipeline now</button></form></header>
<div class="wrap">
 <div class="tabs">{% for k,(label,_) in tabs.items() %}<a href="?tab={{k}}" class="{{'on' if k==tab}}">{{label}} ({{counts[k]}})</a>{% endfor %}</div>
 {% for m in get_flashed_messages() %}<div class="flash">{{m}}</div>{% endfor %}
 {% if not items %}<p>Nothing here.</p>{% endif %}
 {% for it in items %}{% set p = it.payload %}
 <div class="card" id="{{it.key}}">
  <h3>{{p.title}}</h3>
  <span class="tag {{p.kind}}">{{kind_label[p.kind]}}</span><span class="tag {{p.confidence}}">confidence: {{p.confidence}}</span>
  <span class="tag" style="background:#eee;color:#555">{{it.status}}</span>
  <div class="src">
   {% if p.location %}Website: <a href="{{p.location.url}}" target="_blank">{{p.location.name}}</a> — {{p.location.street}}, {{p.location.city}}, {{p.location.state}} {{p.location.zip}} · {{p.location.care_offerings|join(', ')}} · {{p.location.phone}}<br>{% endif %}
   CRM: {% for a in p.accounts %}<a href="{{crm}}/{{a.account_id}}" target="_blank">{{a.name}}</a> ({{a.account_id}}, parent: {{a.parent_label}}, ${{'{:,}'.format(a.lifetime_revenue)}} rev / ${{'{:,}'.format(a.outstanding_ar)}} AR){{', ' if not loop.last}}{% endfor %}
  </div>
  <ul class="ev">{% for e in p.evidence %}<li>{{e}}</li>{% endfor %}</ul>
  {% for act in p.actions %}
   {% if act.op == 'create' %}<b>① Create new account</b>
    <table><tr><th>field</th><th>value</th></tr>{% for f,v in act.fields.items() %}<tr><td>{{f}}</td><td class="chg">{{v}}</td></tr>{% endfor %}</table>
   {% else %}{% set cur = accounts_by_id.get(act.account_id, {}) %}<b>{{'② ' if loop.index>1}}Update {{cur.get('name', act.account_id)}}</b> ({{act.account_id}})
    <table><tr><th>field</th><th>CRM now</th><th>proposed</th></tr>{% for f,v in act.fields.items() %}<tr><td>{{f}}</td><td class="old">{{cur.get(f,'')}}</td><td class="chg">{{ 'id of account created in ①' if v=='$new' else v}}</td></tr>{% endfor %}</table>
   {% endif %}
  {% endfor %}
  {% if it.status == 'pending' %}
  <form method="post" class="actions" action="{{url_for('decide', key=it.key)}}">
   <input name="comment" placeholder="optional reviewer comment">
   <button class="ok" name="decision" value="approve">Approve &amp; write to CRM</button>
   <button class="no" name="decision" value="reject">Reject</button>
  </form>{% endif %}
  {% if it.reviewer_comment %}<div class="src">Reviewer: {{it.reviewer_comment}}</div>{% endif %}
  {% if it.result %}<pre>{{it.result | tojson(indent=1)}}</pre>{% endif %}
 </div>
 {% endfor %}
</div></body></html>
"""


@app.route("/")
def index():
    tab = request.args.get("tab", "pending")
    db = store.connect()
    items = store.list_(db, TABS[tab][1])
    counts = {k: len(store.list_(db, v[1])) for k, v in TABS.items()}
    last_run = db.execute("SELECT * FROM runs WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    accounts_by_id = {a["account_id"]: a for it in items for a in it["payload"]["accounts"]}
    return render_template_string(PAGE, items=items, tab=tab, tabs=TABS, counts=counts, kind_label=KIND_LABEL,
                                  crm=CRM_URL, accounts_by_id=accounts_by_id, last_run=last_run)


@app.route("/p/<path:key>", methods=["POST"])
def decide(key):
    db = store.connect()
    it = store.get(db, key)
    if not it or it["status"] != "pending":
        flash("That proposal is no longer pending.")
        return redirect(url_for("index"))
    comment = request.form.get("comment") or None
    if request.form["decision"] == "reject":
        store.set_status(db, key, "rejected", comment)
        flash(f"Rejected: {it['title']}. It will not be proposed again.")
    else:
        status, result = applier.apply(CRM(), it["payload"])
        store.set_status(db, key, status, comment, result)
        ids = sorted({c["account_id"] for c in result.get("completed", [])})
        links = "\n".join(f"  {CRM_URL}/{i}" for i in ids)
        flash(f"{status.upper()}: {it['title']}\n{result.get('error', '')}\n{links}".strip())
    return redirect(url_for("index"))


@app.route("/run", methods=["POST"])
def run():
    try:
        pipeline.run()
        flash("Pipeline run complete.")
    except BaseException as e:
        flash(f"Pipeline failed: {e}")
    return redirect(url_for("index"))


if __name__ == "__main__":
    import os
    app.run(port=int(os.environ.get("PORT", 5050)), debug=False)
