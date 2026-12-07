import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import store  # noqa: E402
from matcher import build_proposals, norm_name, norm_street  # noqa: E402

BH, CT = "001BH", "001CT"


def acct(aid, name, street, city="Tiffin", state="OH", zip_="44883", parent=BH, rev=0, ar=0, phone="", care="Skilled Nursing"):
    return dict(account_id=aid, name=name, parent_id=parent, billing_street=street, billing_city=city,
                billing_state=state, billing_zip=zip_, care_type=care, status="Active", phone=phone,
                lifetime_revenue=rev, outstanding_ar=ar, chow_current_account="", duplicate_of_account="", note="")


PARENTS = [acct(BH, "Bellhaven Senior Living (Parent Account)", "", parent=""),
           acct(CT, "Cedar Trail Communities (Parent Account)", "", parent="")]


def loc(name="Bellhaven of Tiffin", street="45 St Lawrence Dr", city="Tiffin", zip_="44883"):
    return dict(slug=name.lower().replace(" ", "-"), url="u", name=name, street=street, city=city, state="OH",
                zip=zip_, care_offerings=["Short-Term Rehabilitation & Nursing"], phone="(111) 111-1111")


def test_normalisation():
    assert norm_street("199 Barks Road West") == norm_street("199 Barks Rd W")
    assert norm_street("3313 Wilmington Pk") == norm_street("3313 Wilmington Pike")
    assert norm_name("Bellhaven Rehab and Nursing of Grove City") == norm_name("Bellhaven Rehabilitation & Nursing of Grove City")


def test_chow_when_revenue_and_ar():
    ps = build_proposals([loc()], PARENTS + [acct("A1", "Bellhaven of Tiffin", "45 St Lawrence Drive", parent=CT, rev=100, ar=5)])
    (p,) = [p for p in ps if p["kind"] == "chow"]
    assert p["actions"][0]["op"] == "create" and p["actions"][0]["fields"]["parent_id"] == BH
    assert p["actions"][1] == {"op": "patch", "account_id": "A1", "fields": {"chow_current_account": "$new"}}


def test_reparent_when_no_ar():
    ps = build_proposals([loc()], PARENTS + [acct("A1", "Bellhaven of Tiffin", "45 St Lawrence Dr", parent=CT, rev=100, ar=0)])
    (p,) = [p for p in ps if p["kind"] == "reparent"]
    assert p["actions"][0]["fields"]["parent_id"] == BH


def test_same_name_other_state_is_not_a_match():
    ps = build_proposals([loc("Amberly Manor", "4390 Darrow Rd", "Hudson", "44236")],
                         PARENTS + [acct("A1", "Amberly Manor", "918 S Nevada Ave", "Colorado Springs", "CO", "80903", parent=CT)])
    assert [p["kind"] for p in ps] == ["new_account"]


def test_duplicates_and_rerun_is_idempotent(tmp_path):
    accounts = PARENTS + [acct("A1", "Bellhaven of Tiffin", "45 St Lawrence Dr"), acct("A2", "Cedar Trail of Tiffin", "45 St Lawrence Drive", parent=CT)]
    ps = build_proposals([loc()], accounts)
    dup = [p for p in ps if p["kind"] == "duplicate"][0]
    assert dup["actions"][0]["fields"]["duplicate_of_account"] == "A1"

    db = store.connect(str(tmp_path / "s.db"))
    assert store.upsert_proposals(db, 1, ps) == (1, 0)
    store.set_status(db, dup["key"], "rejected")
    # next day: same findings -> nothing new to review
    assert store.upsert_proposals(db, 2, build_proposals([loc()], accounts, today="2099-01-01")) == (0, 1)
