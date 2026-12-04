# back-office agent for owner/accountant (ADK)
# deploy on agent engine -> register in gemini enterprise
# all tools hit the cloud run api so data is same as voice agent
import json
import os
import urllib.parse
import urllib.request

from google.adk.agents import Agent

API = os.getenv("MUNIM_API_URL", "http://localhost:8080").rstrip("/")
TOKEN = os.getenv("MUNIM_API_TOKEN", "")
MODEL = os.getenv("MUNIM_ADK_MODEL", "gemini-3.8-flash")


def _call(path: str, method: str = "GET", body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", "X-Munim-Token": TOKEN})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def get_customer_dues(min_days_overdue: int = 0) -> dict:
    """Lists customers with outstanding udhaar (credit), oldest dues first.

    Args:
        min_days_overdue: Only include customers whose oldest due is at least this many days old.
    """
    return _call(f"/api/dues?min_days_overdue={int(min_days_overdue)}")


def get_today_summary() -> dict:
    """Returns today's totals: credit sales, cash sales, payments received, outstanding, low stock and overdue customers."""
    return _call("/api/summary")


def lookup_customer(name: str) -> dict:
    """Returns one customer's balance due, credit limit, available credit and days overdue.

    Args:
        name: Customer name as the user says it, e.g. "Sharma ji".
    """
    return _call("/api/customers/" + urllib.parse.quote(name))


def get_stock_report() -> dict:
    """Returns every item with price and quantity in stock."""
    return _call("/api/stock")


def get_ledger(customer: str = "", limit: int = 20) -> dict:
    """Returns recent khata (ledger) entries, optionally for one customer.

    Args:
        customer: Optional customer name filter.
        limit: Maximum number of entries.
    """
    q = urllib.parse.urlencode({"customer": customer, "limit": limit}) if customer else f"limit={int(limit)}"
    return _call("/api/ledger?" + q)


def send_payment_reminders(customer_names: list[str] | None = None, min_days_overdue: int = 30) -> dict:
    """Sends WhatsApp payment reminders with UPI pay-links. Always confirm the list with the user before calling.

    Args:
        customer_names: Specific customers to remind. If empty, reminds everyone overdue by min_days_overdue.
        min_days_overdue: Threshold used when customer_names is empty.
    """
    return _call("/api/reminders", "POST", {"customer_names": customer_names or None, "min_days_overdue": min_days_overdue})


root_agent = Agent(
    name="munim_backoffice",
    model=MODEL,
    description="MunimAI back-office: answers questions about a shop's khata (udhaar/credit), collections, daily sales and stock, "
                "and can send WhatsApp payment reminders.",
    instruction=(
        "You are MunimAI's back-office assistant for an Indian kirana/wholesale business owner or accountant. "
        "Answer in the user's language (English, Hindi or Hinglish). Always use the tools for numbers; never guess. "
        "Present money in Indian format (₹1,25,000). Be concise; use a short table for lists. "
        "Before send_payment_reminders, show who will be reminded and ask for confirmation. "
        "Useful insights: who is overdue more than 30 or 45 days, customers near their credit limit, low-stock items."
    ),
    tools=[get_customer_dues, get_today_summary, lookup_customer, get_stock_report, get_ledger, send_payment_reminders],
)
