from app.store import MunimStore


def test_credit_sale_full_flow_with_correction():
    s = MunimStore()
    d1 = s.prepare_transaction("credit_sale", "Sharma ji", [{"name": "Fortune tel", "qty": 5}, {"name": "Parle-G", "qty": 2}])
    assert d1["status"] == "ready" and d1["total"] == 845
    # spoken correction: teen Parle-G
    d2 = s.prepare_transaction("credit_sale", "sharma", [{"name": "fortune", "qty": 5}, {"name": "parle g", "qty": 3}],
                               replaces_draft_id=d1["draft_id"])
    assert d2["total"] == 855 and d2["new_balance"] == 4355
    assert s.confirm_transaction(d1["draft_id"])["status"] == "error"  # superseded
    r = s.confirm_transaction(d2["draft_id"])
    assert r["status"] == "posted" and "upi_payment_link" in r["actions_done"]
    assert s.items["fortune-oil-1l"]["stock"] == 35 and s.customers["sharma"]["balance"] == 4355
    assert any(m["to"] == "Sharma ji" and "upi://" in m["text"] for m in s.outbox)


def test_duplicate_then_allowed():
    s = MunimStore()
    a = s.prepare_transaction("credit_sale", "Bittu", [{"name": "maggi", "qty": 2}])
    s.confirm_transaction(a["draft_id"])
    b = s.prepare_transaction("credit_sale", "Bittu", [{"name": "maggi", "qty": 2}])
    assert b["status"] == "needs_clarification" and b["exceptions"][0]["code"] == "possible_duplicate"
    c = s.prepare_transaction("credit_sale", "Bittu", [{"name": "maggi", "qty": 2}], allow_duplicate=True)
    assert c["status"] == "ready"


def test_over_limit_needs_owner_then_approve():
    s = MunimStore()
    d = s.prepare_transaction("credit_sale", "Verma Stores", [{"name": "atta", "qty": 2}])
    assert d["status"] == "needs_owner_approval"
    codes = {e["code"] for e in d["exceptions"]}
    assert {"over_credit_limit", "long_overdue"} <= codes
    w = s.confirm_transaction(d["draft_id"])
    assert w["status"] == "waiting_for_owner"
    assert s.customers["verma-stores"]["balance"] == 4800  # nothing posted yet
    res = s.decide_approval(w["approval_id"], True)
    assert res["status"] == "approved" and res["result"]["status"] == "posted"
    assert s.customers["verma-stores"]["balance"] == 5370


def test_reject_posts_nothing():
    s = MunimStore()
    d = s.prepare_transaction("credit_sale", "Verma", [{"name": "atta", "qty": 1}])
    w = s.confirm_transaction(d["draft_id"])
    assert s.decide_approval(w["approval_id"], False)["status"] == "rejected"
    assert s.customers["verma-stores"]["balance"] == 4800 and not s.ledger


def test_unknown_item_and_customer_suggestions():
    s = MunimStore()
    d = s.prepare_transaction("credit_sale", "Sharmaa", [{"name": "xyz powder", "qty": 1}])
    codes = [e["code"] for e in d["exceptions"]]
    assert "unknown_item" in codes and d["status"] == "needs_clarification"


def test_low_stock_blocks_with_substitute():
    s = MunimStore()
    d = s.prepare_transaction("cash_sale", None, [{"name": "surf excel", "qty": 10}])
    assert d["exceptions"][0]["code"] == "insufficient_stock"


def test_payment_received_and_undo():
    s = MunimStore()
    d = s.prepare_transaction("payment_received", "Gupta ji", amount=2000, payment_mode="upi")
    assert d["status"] == "ready" and d["new_balance"] == 1400
    s.confirm_transaction(d["draft_id"])
    assert s.customers["gupta"]["balance"] == 1400
    u = s.undo_last_transaction()
    assert u["status"] == "reversed" and s.customers["gupta"]["balance"] == 3400


def test_dues_and_reminders():
    s = MunimStore()
    dues = s.get_customer_dues(30)
    assert [c["name"] for c in dues["customers"]] == ["Verma Stores", "Meena Tiffin Service", "Gupta ji"]
    r = s.send_payment_reminders(min_days_overdue=30)
    assert r["sent"] == 3
    assert s.get_today_summary()["total_outstanding"] == 14500
