# tool declarations for gemini live + dispatcher
from __future__ import annotations

import time

from .store import STORE

S, O, A, N, B = "STRING", "OBJECT", "ARRAY", "NUMBER", "BOOLEAN"

FUNCTIONS = [
    {
        "name": "prepare_transaction",
        "description": "Phase 1 of every write. Validates and prices a khata transaction WITHOUT saving it. "
                       "Use for udhaar/credit sale, cash sale, payment received (jama) and returns. Returns a draft_id, "
                       "a readback sentence, and exceptions (unknown item/customer, low stock, over credit limit, duplicate).",
        "parameters": {
            "type": O,
            "properties": {
                "txn_type": {"type": S, "enum": ["credit_sale", "cash_sale", "payment_received", "return"]},
                "customer_name": {"type": S, "description": "Customer as spoken, e.g. 'Sharma ji', 'Verma Stores'. Optional for cash_sale."},
                "items": {"type": A, "description": "Line items for sales/returns.",
                          "items": {"type": O, "properties": {
                              "name": {"type": S, "description": "Item as spoken, e.g. 'Fortune tel', 'Parle-G', 'atta'."},
                              "qty": {"type": N, "description": "Quantity in the item's unit (litre, packet, kg, bag)."},
                              "unit_price": {"type": N, "description": "Only if the merchant states a special price."}},
                              "required": ["name", "qty"]}},
                "amount": {"type": N, "description": "Rupee amount, required for payment_received."},
                "payment_mode": {"type": S, "description": "cash, upi, card (optional)."},
                "allow_duplicate": {"type": B, "description": "Set true only after the merchant confirms a repeat entry is intended."},
                "replaces_draft_id": {"type": S, "description": "When the merchant corrects a previous draft, pass its id."},
            },
            "required": ["txn_type"],
        },
    },
    {
        "name": "confirm_transaction",
        "description": "Phase 2. Posts a prepared draft: ledger entry, stock update, GST bill, WhatsApp receipt and UPI link. "
                       "ONLY call after the merchant explicitly confirms the readback (haan / pakka / yes / theek hai). "
                       "If the draft needs owner approval it sends a WhatsApp approval request and returns waiting_for_owner.",
        "parameters": {"type": O, "properties": {"draft_id": {"type": S}}, "required": ["draft_id"]},
    },
    {
        "name": "cancel_draft",
        "description": "Cancel a prepared draft when the merchant says no / cancel / rehne do.",
        "parameters": {"type": O, "properties": {"draft_id": {"type": S}}, "required": ["draft_id"]},
    },
    {
        "name": "undo_last_transaction",
        "description": "Reverse the most recent posted entry (within 5 minutes): khata, stock and bill. Confirm with the merchant first.",
        "parameters": {"type": O, "properties": {}},
    },
    {
        "name": "lookup_customer",
        "description": "Get a customer's balance due, credit limit, available credit and days overdue.",
        "parameters": {"type": O, "properties": {"name": {"type": S}}, "required": ["name"]},
    },
    {
        "name": "check_stock",
        "description": "Get price and stock on hand for an item.",
        "parameters": {"type": O, "properties": {"item_name": {"type": S}}, "required": ["item_name"]},
    },
    {
        "name": "get_customer_dues",
        "description": "List customers with outstanding dues, oldest first. Use for 'kiska paisa baaki hai', collections questions.",
        "parameters": {"type": O, "properties": {"min_days_overdue": {"type": N, "description": "Filter, e.g. 30."}}},
    },
    {
        "name": "send_payment_reminders",
        "description": "Send WhatsApp payment reminders with UPI pay-links. Either named customers, or everyone overdue more than min_days_overdue. "
                       "Confirm the list with the merchant before sending.",
        "parameters": {"type": O, "properties": {
            "customer_names": {"type": A, "items": {"type": S}},
            "min_days_overdue": {"type": N}}},
    },
    {
        "name": "get_today_summary",
        "description": "Aaj ka hisaab: today's sales, udhaar, payments, outstanding, low stock and overdue customers.",
        "parameters": {"type": O, "properties": {}},
    },
]

TOOLS = [{"function_declarations": FUNCTIONS}]

_IMPL = {
    "prepare_transaction": STORE.prepare_transaction,
    "confirm_transaction": STORE.confirm_transaction,
    "cancel_draft": STORE.cancel_draft,
    "undo_last_transaction": STORE.undo_last_transaction,
    "lookup_customer": STORE.lookup_customer,
    "check_stock": STORE.check_stock,
    "get_customer_dues": STORE.get_customer_dues,
    "send_payment_reminders": STORE.send_payment_reminders,
    "get_today_summary": STORE.get_today_summary,
}


def dispatch(name: str, args: dict | None) -> dict:
    fn = _IMPL.get(name)
    if not fn:
        return {"status": "error", "message": f"unknown tool {name}"}
    t0 = time.time()
    try:
        out = fn(**(args or {}))
    except TypeError as e:
        out = {"status": "error", "message": f"bad arguments: {e}"}
    except Exception as e:  # dont let a tool error kill the voice session
        out = {"status": "error", "message": str(e)}
    STORE.metrics["voice_actions"] += 1
    if name not in ("prepare_transaction", "confirm_transaction"):
        STORE.log("tool", f"{name}", ", ".join(f"{k}={v}" for k, v in (args or {}).items())[:120], (time.time() - t0) * 1000)
    return out
