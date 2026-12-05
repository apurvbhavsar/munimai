# khata + stock + credit rules + approvals + whatsapp outbox
# keeping everything in memory for now (cloud run min=max=1), will move to firestore later
# all methods return plain dicts so live agent / REST / ADK agent can share them
from __future__ import annotations

import copy
import difflib
import itertools
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
UNDO_WINDOW_S = 5 * 60
DUPLICATE_WINDOW_S = 120
OVERDUE_APPROVAL_DAYS = 45
UPI_VPA = "munimdemo@okaxis"


def _now() -> float:
    return time.time()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, IST).strftime("%d %b %H:%M:%S")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower().strip()
    for junk in (" ji", " bhai", " bhaiya", " saab", " sahab", " seth", "ji ", "shri ", "mr ", "mrs "):
        s = s.replace(junk, " ")
    return " ".join(s.replace(".", " ").replace("-", " ").split())


SEED_ITEMS = [
    # (id, name, aliases, unit, price, stock, min price)
    ("fortune-oil-1l", "Fortune Sunflower Oil 1 L", ["fortune", "fortune tel", "tel", "oil", "sunflower oil", "तेल"], "litre", 165, 40, 155),
    ("parle-g", "Parle-G Biscuit", ["parle", "parle g", "parleg", "biscuit", "बिस्किट"], "packet", 10, 120, 9),
    ("aashirvaad-atta-5kg", "Aashirvaad Atta 5 kg", ["atta", "aata", "aashirvaad", "ashirwad", "gehu atta", "आटा"], "bag", 285, 18, 270),
    ("tata-salt-1kg", "Tata Salt 1 kg", ["salt", "namak", "tata namak", "नमक"], "packet", 28, 60, 26),
    ("amul-butter-100g", "Amul Butter 100 g", ["butter", "makhan", "amul"], "pack", 58, 25, 55),
    ("toor-dal-1kg", "Toor Dal 1 kg", ["dal", "daal", "toor", "arhar", "tuvar", "दाल"], "kg", 160, 30, 150),
    ("sugar-1kg", "Sugar 1 kg", ["sugar", "cheeni", "chini", "shakkar", "चीनी"], "kg", 45, 80, 42),
    ("maggi", "Maggi Noodles 70 g", ["maggi", "noodles", "maggie"], "packet", 14, 90, 13),
    ("surf-excel-1kg", "Surf Excel 1 kg", ["surf", "surf excel", "detergent", "sarf"], "packet", 135, 6, 128),
    ("red-label-500g", "Brooke Bond Red Label 500 g", ["chai", "chai patti", "tea", "red label", "patti"], "pack", 270, 12, 260),
]

SEED_CUSTOMERS = [
    # (id, name, aliases, phone, limit, balance, days since oldest due)
    ("sharma", "Sharma ji", ["sharma", "sharma uncle", "शर्मा"], "+91 98xxxx1021", 5000, 3500, 12),
    ("gupta", "Gupta ji", ["gupta", "gupta uncle", "गुप्ता"], "+91 97xxxx4410", 8000, 3400, 33),
    ("verma-stores", "Verma Stores", ["verma", "verma store", "verma ji", "वर्मा"], "+91 99xxxx7781", 5000, 4800, 52),
    ("bittu", "Bittu (Rakesh)", ["bittu", "rakesh", "बिट्टू"], "+91 90xxxx2290", 2000, 650, 6),
    ("patel", "Patel bhai", ["patel", "patel bhai", "पटेल"], "+91 96xxxx5512", 10000, 0, 0),
    ("meena-tiffin", "Meena Tiffin Service", ["meena", "meena tiffin", "meena didi", "tiffin wali"], "+91 93xxxx6604", 6000, 2150, 41),
]


class MunimStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.reset()

    # ------------------------------------------------------------------ setup
    def reset(self) -> dict:
        with self._lock:
            now = _now()
            self.items = {
                i: dict(id=i, name=n, aliases=a, unit=u, price=p, stock=s, floor_price=f)
                for i, n, a, u, p, s, f in SEED_ITEMS
            }
            self.customers = {
                c: dict(id=c, name=n, aliases=a, phone=ph, credit_limit=lim, balance=bal,
                        oldest_due_ts=(now - d * 86400) if bal > 0 else None)
                for c, n, a, ph, lim, bal, d in SEED_CUSTOMERS
            }
            self.ledger: list[dict] = []
            self.drafts: dict[str, dict] = {}
            self.approvals: dict[str, dict] = {}
            self.outbox: list[dict] = []
            self.events: list[dict] = []
            self._ids = itertools.count(1)
            self._inv = itertools.count(1001)
            self._evt = itertools.count(1)
            self.metrics = dict(transactions=0, voice_actions=0, approvals=0, exceptions=0, reminders=0, undos=0)
            self.log("system", "Demo data loaded", f"{len(self.customers)} customers, {len(self.items)} SKUs")
            return {"ok": True}

    def _id(self, prefix: str) -> str:
        return f"{prefix}-{next(self._ids):04d}"

    def log(self, kind: str, title: str, detail: str = "", ms: float | None = None) -> dict:
        e = dict(id=next(self._evt), ts=_now(), time=_iso(_now()), kind=kind, title=title, detail=detail,
                 ms=None if ms is None else round(ms))
        self.events.append(e)
        self.events = self.events[-200:]
        return e

    # --------------------------------------------------------------- matching
    def _match(self, query: str, pool: dict, label: str):
        q = _norm(query)
        if not q:
            return None, []
        scored = []
        for obj in pool.values():
            names = [_norm(obj["name"])] + [_norm(a) for a in obj.get("aliases", [])]
            best = 0.0
            for n in names:
                if q == n:
                    best = max(best, 1.0)
                elif q in n.split() or n in q.split() or (len(q) > 3 and (q in n or n in q)):
                    best = max(best, 0.9)
                else:
                    best = max(best, difflib.SequenceMatcher(None, q, n).ratio())
            scored.append((best, obj))
        scored.sort(key=lambda t: -t[0])
        top_score, top = scored[0]
        suggestions = [o["name"] for s, o in scored[:3] if s >= 0.45]
        if top_score >= 0.78 and (len(scored) < 2 or top_score - scored[1][0] >= 0.05 or top_score >= 0.95):
            return top, suggestions
        return None, suggestions

    def _cust_view(self, c: dict) -> dict:
        days = 0
        if c["balance"] > 0 and c["oldest_due_ts"]:
            days = int((_now() - c["oldest_due_ts"]) // 86400)
        return dict(id=c["id"], name=c["name"], phone=c["phone"], credit_limit=c["credit_limit"],
                    balance_due=c["balance"], available_credit=c["credit_limit"] - c["balance"], oldest_due_days=days)

    # ------------------------------------------------------------- read tools
    def lookup_customer(self, name: str) -> dict:
        c, sugg = self._match(name, self.customers, "customer")
        if not c:
            return {"found": False, "query": name, "did_you_mean": sugg}
        return {"found": True, **self._cust_view(c)}

    def check_stock(self, item_name: str) -> dict:
        it, sugg = self._match(item_name, self.items, "item")
        if not it:
            return {"found": False, "query": item_name, "did_you_mean": sugg}
        return {"found": True, "item": it["name"], "price": it["price"], "unit": it["unit"], "in_stock": it["stock"],
                "low_stock": it["stock"] <= 5}

    def get_customer_dues(self, min_days_overdue: int = 0) -> dict:
        rows = [self._cust_view(c) for c in self.customers.values() if c["balance"] > 0]
        rows = [r for r in rows if r["oldest_due_days"] >= (min_days_overdue or 0)]
        rows.sort(key=lambda r: (-r["oldest_due_days"], -r["balance_due"]))
        return {"count": len(rows), "total_due": sum(r["balance_due"] for r in rows), "customers": rows}

    def get_today_summary(self) -> dict:
        start = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        today = [e for e in self.ledger if e["ts"] >= start and e["status"] == "posted"]
        by = lambda t: sum(e["amount"] for e in today if e["type"] == t)
        low = [i["name"] for i in self.items.values() if i["stock"] <= 5]
        dues = self.get_customer_dues(30)
        return {"entries": len(today), "credit_sales": by("credit_sale"), "cash_sales": by("cash_sale"),
                "payments_received": by("payment_received"), "returns": by("return"),
                "total_outstanding": sum(c["balance"] for c in self.customers.values()),
                "low_stock_items": low, "customers_overdue_30d": [c["name"] for c in dues["customers"]],
                "approvals_today": self.metrics["approvals"]}

    # ------------------------------------------------------ write: two-phase
    def prepare_transaction(self, txn_type: str, customer_name: str | None = None, items: list | None = None,
                            amount: float | None = None, payment_mode: str | None = None,
                            allow_duplicate: bool = False, replaces_draft_id: str | None = None) -> dict:
        # step 1 - only validates + prices, nothing saved yet
        with self._lock:
            t0 = _now()
            txn_type = (txn_type or "").strip().lower().replace(" ", "_")
            alias = {"udhaar": "credit_sale", "credit": "credit_sale", "sale": "cash_sale", "cash": "cash_sale",
                     "payment": "payment_received", "jama": "payment_received", "return": "return"}
            txn_type = alias.get(txn_type, txn_type)
            if txn_type not in ("credit_sale", "cash_sale", "payment_received", "return"):
                return {"status": "error", "message": "txn_type must be credit_sale, cash_sale, payment_received or return"}
            if replaces_draft_id and replaces_draft_id in self.drafts:
                self.drafts[replaces_draft_id]["status"] = "superseded"
            exceptions: list[dict] = []
            cust = None
            if customer_name:
                cust, sugg = self._match(customer_name, self.customers, "customer")
                if not cust:
                    exceptions.append(dict(code="unknown_customer", blocking=True,
                                           message=f"Customer '{customer_name}' not found.", suggestions=sugg))
            elif txn_type != "cash_sale":
                exceptions.append(dict(code="missing_customer", blocking=True, message="Which customer?", suggestions=[]))

            lines = []
            for raw in items or []:
                name = (raw or {}).get("name") or (raw or {}).get("item") or ""
                try:
                    qty = float((raw or {}).get("qty") or (raw or {}).get("quantity") or 1)
                except (TypeError, ValueError):
                    qty = 1
                it, sugg = self._match(name, self.items, "item")
                if not it:
                    exceptions.append(dict(code="unknown_item", blocking=True, message=f"Item '{name}' not in catalogue.",
                                           suggestions=sugg))
                    continue
                if qty <= 0:
                    exceptions.append(dict(code="bad_quantity", blocking=True, message=f"Quantity for {it['name']} must be positive."))
                    continue
                unit_price = it["price"]
                if raw.get("unit_price"):
                    unit_price = float(raw["unit_price"])
                    if unit_price < it["floor_price"]:
                        exceptions.append(dict(code="below_price_floor", blocking=False, needs_owner=True,
                                               message=f"{it['name']} at ₹{unit_price:g} is below floor ₹{it['floor_price']}."))
                if txn_type in ("credit_sale", "cash_sale") and qty > it["stock"]:
                    subs = [o["name"] for o in self.items.values() if o["id"] != it["id"] and o["unit"] == it["unit"]
                            and o["stock"] >= qty][:2]
                    exceptions.append(dict(code="insufficient_stock", blocking=True,
                                           message=f"Only {it['stock']:g} {it['unit']} of {it['name']} in stock.",
                                           suggestions=subs))
                lines.append(dict(item_id=it["id"], item=it["name"], qty=qty, unit=it["unit"], unit_price=unit_price,
                                  line_total=round(qty * unit_price, 2)))

            if txn_type == "payment_received":
                total = float(amount or 0)
                if total <= 0:
                    exceptions.append(dict(code="missing_amount", blocking=True, message="How much was paid?"))
                elif cust and total > cust["balance"]:
                    exceptions.append(dict(code="overpayment", blocking=False,
                                           message=f"Paid ₹{total:g} but due is only ₹{cust['balance']:g}; extra will be advance."))
            else:
                total = round(sum(l["line_total"] for l in lines), 2)
                if not lines and not any(e["blocking"] for e in exceptions):
                    exceptions.append(dict(code="no_items", blocking=True, message="Which items?"))

            new_balance = None
            if cust:
                delta = {"credit_sale": total, "payment_received": -total, "return": -total}.get(txn_type, 0)
                new_balance = round(cust["balance"] + delta, 2)
                if txn_type == "credit_sale":
                    view = self._cust_view(cust)
                    if new_balance > cust["credit_limit"]:
                        exceptions.append(dict(code="over_credit_limit", blocking=False, needs_owner=True,
                                               message=f"New balance ₹{new_balance:g} crosses limit ₹{cust['credit_limit']}."))
                    if view["oldest_due_days"] >= OVERDUE_APPROVAL_DAYS:
                        exceptions.append(dict(code="long_overdue", blocking=False, needs_owner=True,
                                               message=f"Oldest due is {view['oldest_due_days']} days old."))

            if not allow_duplicate and cust:
                sig = sorted((l["item_id"], l["qty"]) for l in lines)
                for e in reversed(self.ledger[-20:]):
                    if _now() - e["ts"] > DUPLICATE_WINDOW_S:
                        break
                    if (e["status"] == "posted" and e["type"] == txn_type and e["customer_id"] == cust["id"]
                            and sorted((l["item_id"], l["qty"]) for l in e["lines"]) == sig and abs(e["amount"] - total) < 0.01):
                        exceptions.append(dict(code="possible_duplicate", blocking=True,
                                               message=f"Same entry was posted {int(_now() - e['ts'])} s ago ({e['invoice_no']}). "
                                                       "Ask if it should be entered again; if yes call again with allow_duplicate=true."))
                        break

            blocking = [e for e in exceptions if e.get("blocking")]
            owner = [e for e in exceptions if e.get("needs_owner")]
            status = "needs_clarification" if blocking else ("needs_owner_approval" if owner else "ready")
            draft_id = self._id("D")
            draft = dict(id=draft_id, ts=_now(), type=txn_type, customer_id=cust["id"] if cust else None,
                         customer=cust["name"] if cust else None, lines=lines, total=total, payment_mode=payment_mode,
                         new_balance=new_balance, exceptions=exceptions, status=status)
            self.drafts[draft_id] = draft
            if exceptions:
                self.metrics["exceptions"] += len(exceptions)
            readback = self._readback(draft)
            self.log("tool", f"prepare_transaction → {status}",
                     f"{txn_type} · {draft['customer'] or 'walk-in'} · ₹{total:g}" +
                     (f" · {', '.join(e['code'] for e in exceptions)}" if exceptions else ""), (_now() - t0) * 1000)
            out = {"draft_id": draft_id, "status": status, "txn_type": txn_type, "customer": draft["customer"],
                   "lines": [{k: l[k] for k in ("item", "qty", "unit", "unit_price", "line_total")} for l in lines],
                   "total": total, "new_balance": new_balance, "exceptions": exceptions, "readback": readback}
            if status == "ready":
                out["next_step"] = "Read the readback to the merchant and ask for confirmation. Call confirm_transaction only after an explicit yes."
            elif status == "needs_owner_approval":
                out["next_step"] = ("Tell the merchant this needs the owner's approval. If the merchant still wants it, "
                                    "call confirm_transaction; it will send the request to the owner and wait.")
            else:
                out["next_step"] = "Ask ONE short clarifying question about the blocking exception, then call prepare_transaction again."
            return out

    def _readback(self, d: dict) -> str:
        parts = [f"{l['qty']:g} {l['item']} ₹{l['line_total']:g}" for l in d["lines"]]
        label = {"credit_sale": "udhaar", "cash_sale": "cash sale", "payment_received": "payment received", "return": "return"}[d["type"]]
        who = d["customer"] or "walk-in customer"
        body = ", ".join(parts) if parts else ""
        s = f"{who}: {body}{'; ' if body else ''}total ₹{d['total']:g} {label}"
        if d["new_balance"] is not None:
            s += f"; new balance ₹{d['new_balance']:g}"
        return s

    def confirm_transaction(self, draft_id: str) -> dict:
        # step 2 - actually post it (khata, stock, bill, whatsapp)
        with self._lock:
            t0 = _now()
            d = self.drafts.get(draft_id)
            if not d:
                return {"status": "error", "message": f"No draft {draft_id}. Call prepare_transaction first."}
            if d["status"] in ("posted",):
                return {"status": "already_posted", "invoice_no": d.get("invoice_no")}
            if d["status"] in ("superseded", "cancelled", "rejected"):
                return {"status": "error", "message": f"Draft is {d['status']}; prepare a new one."}
            if d["status"] == "needs_clarification":
                return {"status": "error", "message": "Draft has blocking exceptions; clarify and prepare again."}
            if d["status"] == "pending_owner":
                return {"status": "waiting_for_owner", "approval_id": d.get("approval_id")}
            if d["status"] == "needs_owner_approval":
                ap_id = self._id("A")
                reasons = "; ".join(e["message"].rstrip(".") for e in d["exceptions"] if e.get("needs_owner"))
                self.approvals[ap_id] = dict(id=ap_id, ts=_now(), draft_id=draft_id, status="pending", reason=reasons,
                                             summary=self._readback(d))
                d["status"] = "pending_owner"; d["approval_id"] = ap_id
                self._whatsapp("Owner (Ramesh bhai)", f"🔔 Approval needed: {self._readback(d)}. Reason: {reasons}", "approval",
                               approval_id=ap_id)
                self.log("approval", "Owner approval requested (WhatsApp)", reasons, (_now() - t0) * 1000)
                return {"status": "waiting_for_owner", "approval_id": ap_id,
                        "say": "Tell the merchant the request has gone to the owner on WhatsApp and you will update them."}
            return self._post(d, t0)

    def _post(self, d: dict, t0: float) -> dict:
        cust = self.customers.get(d["customer_id"]) if d["customer_id"] else None
        for l in d["lines"]:
            it = self.items[l["item_id"]]
            if d["type"] in ("credit_sale", "cash_sale"):
                it["stock"] = round(it["stock"] - l["qty"], 3)
            elif d["type"] == "return":
                it["stock"] = round(it["stock"] + l["qty"], 3)
        if cust:
            prev = cust["balance"]
            cust["balance"] = d["new_balance"]
            if prev <= 0 < cust["balance"]:
                cust["oldest_due_ts"] = _now()
            if cust["balance"] <= 0:
                cust["oldest_due_ts"] = None
        inv = f"MUN-{next(self._inv)}"
        entry = dict(id=self._id("L"), ts=_now(), time=_iso(_now()), type=d["type"], customer_id=d["customer_id"],
                     customer=d["customer"], lines=copy.deepcopy(d["lines"]), amount=d["total"],
                     balance_after=d["new_balance"], invoice_no=inv, status="posted", draft_id=d["id"],
                     approved_by=d.get("approved_by"))
        self.ledger.append(entry)
        d["status"] = "posted"; d["invoice_no"] = inv
        self.metrics["transactions"] += 1
        upi = None
        if d["type"] == "credit_sale" and cust:
            upi = f"upi://pay?pa={UPI_VPA}&pn=MunimAI%20Demo&am={d['total']:g}&tn={inv}"
        if cust:
            msg = f"🧾 {inv} · {self._readback(d)}."
            if upi:
                msg += f" Pay via UPI: {upi}"
            self._whatsapp(cust["name"], msg, "receipt")
        self.log("action", f"Posted {inv}",
                 f"khata ✓ · stock ✓ · GST bill ✓{' · WhatsApp receipt ✓' if cust else ''}{' · UPI link ✓' if upi else ''}",
                 (_now() - t0) * 1000)
        return {"status": "posted", "invoice_no": inv, "amount": d["total"], "new_balance": d["new_balance"],
                "actions_done": ["ledger_entry", "stock_update", "gst_bill"] + (["whatsapp_receipt"] if cust else []) +
                                (["upi_payment_link"] if upi else []),
                "undo_available_for_seconds": UNDO_WINDOW_S}

    def cancel_draft(self, draft_id: str) -> dict:
        with self._lock:
            d = self.drafts.get(draft_id)
            if not d or d["status"] == "posted":
                return {"status": "error", "message": "Nothing to cancel."}
            d["status"] = "cancelled"
            self.log("tool", "Draft cancelled", draft_id)
            return {"status": "cancelled"}

    def undo_last_transaction(self) -> dict:
        with self._lock:
            for e in reversed(self.ledger):
                if e["status"] != "posted":
                    continue
                if _now() - e["ts"] > UNDO_WINDOW_S:
                    return {"status": "error", "message": "Undo window (5 min) has passed for the last entry."}
                for l in e["lines"]:
                    it = self.items[l["item_id"]]
                    if e["type"] in ("credit_sale", "cash_sale"):
                        it["stock"] += l["qty"]
                    elif e["type"] == "return":
                        it["stock"] -= l["qty"]
                if e["customer_id"]:
                    c = self.customers[e["customer_id"]]
                    delta = {"credit_sale": e["amount"], "payment_received": -e["amount"], "return": -e["amount"]}.get(e["type"], 0)
                    c["balance"] = round(c["balance"] - delta, 2)
                    if c["balance"] <= 0:
                        c["oldest_due_ts"] = None
                e["status"] = "reversed"
                self.metrics["undos"] += 1
                self.log("action", f"Undo {e['invoice_no']}", "khata, stock and bill reversed")
                return {"status": "reversed", "invoice_no": e["invoice_no"], "customer": e["customer"], "amount": e["amount"]}
            return {"status": "error", "message": "No entry to undo."}

    def send_payment_reminders(self, customer_names: list | None = None, min_days_overdue: int = 30) -> dict:
        with self._lock:
            targets = []
            if customer_names:
                for n in customer_names:
                    c, _ = self._match(n, self.customers, "customer")
                    if c and c["balance"] > 0:
                        targets.append(c)
            else:
                ids = {r["id"] for r in self.get_customer_dues(min_days_overdue)["customers"]}
                targets = [self.customers[i] for i in ids]
            sent = []
            for c in targets:
                link = f"upi://pay?pa={UPI_VPA}&pn=MunimAI%20Demo&am={c['balance']:g}"
                self._whatsapp(c["name"], f"🙏 Namaste {c['name']}, aapka ₹{c['balance']:g} baaki hai. "
                                          f"Aasaani se UPI se bharein: {link}", "reminder")
                sent.append({"customer": c["name"], "amount": c["balance"]})
            self.metrics["reminders"] += len(sent)
            self.log("action", f"WhatsApp reminders sent ({len(sent)})", ", ".join(s["customer"] for s in sent))
            return {"sent": len(sent), "reminders": sent}

    # ------------------------------------------------------------- approvals
    def decide_approval(self, approval_id: str, approve: bool, by: str = "owner") -> dict:
        with self._lock:
            t0 = _now()
            ap = self.approvals.get(approval_id)
            if not ap or ap["status"] != "pending":
                return {"status": "error", "message": "Approval not pending."}
            d = self.drafts[ap["draft_id"]]
            ap["status"] = "approved" if approve else "rejected"
            ap["decided_ts"] = _now()
            self.metrics["approvals"] += 1
            if approve:
                d["status"] = "approved"; d["approved_by"] = by
                self.log("approval", "Owner APPROVED on WhatsApp", ap["summary"], (_now() - ap["ts"]) * 1000)
                res = self._post(d, t0)
                return {"status": "approved", "result": res, "summary": ap["summary"]}
            d["status"] = "rejected"
            self.log("approval", "Owner REJECTED on WhatsApp", ap["summary"])
            return {"status": "rejected", "summary": ap["summary"]}

    # --------------------------------------------------------------- helpers
    def _whatsapp(self, to: str, text: str, kind: str, **extra) -> None:
        self.outbox.append(dict(id=self._id("W"), ts=_now(), time=_iso(_now()), to=to, text=text, kind=kind, **extra))
        self.outbox = self.outbox[-100:]

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "customers": sorted((self._cust_view(c) for c in self.customers.values()), key=lambda r: -r["balance_due"]),
                "items": sorted(({k: i[k] for k in ("id", "name", "unit", "price", "stock")} for i in self.items.values()),
                                key=lambda r: r["name"]),
                "ledger": list(reversed(self.ledger[-30:])),
                "approvals": sorted(self.approvals.values(), key=lambda a: -a["ts"])[:20],
                "outbox": list(reversed(self.outbox[-40:])),
                "events": self.events[-80:],
                "metrics": self.metrics,
            }


STORE = MunimStore()
