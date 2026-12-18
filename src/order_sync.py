"""Arabic order-sync automation: signed webhooks in, reliable delivery out.

Pipeline: verify HMAC signature -> normalise Arabic order payload ->
deduplicate by idempotency key (SQLite) -> deliver to a downstream system
with exponential-backoff retries -> build an Arabic customer notification.

Standard library only. The core is framework-agnostic; ``server.py`` is a
thin stdlib HTTP adapter, so the same logic drops into Flask/FastAPI/Django.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
import time
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Callable, Optional

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
MAX_ATTEMPTS = 5


class OrderError(ValueError):
    """Payload failed validation; message is safe to return to the sender."""


def to_western_digits(text: str) -> str:
    return str(text).translate(ARABIC_DIGITS)


def normalise_phone(raw: str, default_country: str = "967") -> str:
    """Return an E.164-style number (digits only, with country code).

    Accepts Arabic-Indic digits, spaces, dashes, leading 00 or +, and local
    numbers starting with 0. Raises OrderError for anything implausible.
    """
    digits = re.sub(r"\D", "", to_western_digits(raw or ""))
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("0"):
        digits = default_country + digits[1:]
    elif len(digits) == 9 and not digits.startswith(default_country):
        digits = default_country + digits
    if not (10 <= len(digits) <= 15):
        raise OrderError(f"invalid phone number: {raw!r}")
    return digits


def parse_money(raw) -> Decimal:
    try:
        value = Decimal(to_western_digits(str(raw)).replace(",", "").strip())
    except InvalidOperation:
        raise OrderError(f"invalid amount: {raw!r}") from None
    if value < 0:
        raise OrderError("amount must not be negative")
    return value.quantize(Decimal("0.01"))


@dataclass
class Order:
    external_id: str
    customer_name: str
    phone: str
    items: list
    total: Decimal
    currency: str = "YER"
    city: str = ""
    notes: str = ""

    def as_dict(self) -> dict:
        return {
            "external_id": self.external_id,
            "customer_name": self.customer_name,
            "phone": self.phone,
            "items": self.items,
            "total": str(self.total),
            "currency": self.currency,
            "city": self.city,
            "notes": self.notes,
        }


def normalise_order(payload: dict) -> Order:
    """Validate and clean one incoming order payload (Arabic-friendly)."""
    if not isinstance(payload, dict):
        raise OrderError("payload must be a JSON object")
    external_id = str(payload.get("id") or payload.get("order_id") or "").strip()
    if not external_id:
        raise OrderError("missing order id")
    name = " ".join(str(payload.get("customer_name") or payload.get("name") or "").split())
    if not name:
        raise OrderError("missing customer name")
    phone = normalise_phone(payload.get("phone") or payload.get("mobile") or "")
    raw_items = payload.get("items") or []
    if not raw_items:
        raise OrderError("order has no items")
    items, computed = [], Decimal("0")
    for entry in raw_items:
        qty = int(to_western_digits(str(entry.get("qty", 1))))
        price = parse_money(entry.get("price", 0))
        if qty <= 0:
            raise OrderError("item quantity must be positive")
        title = " ".join(str(entry.get("title") or entry.get("name") or "").split())
        if not title:
            raise OrderError("item is missing a title")
        items.append({"title": title, "qty": qty, "price": str(price)})
        computed += price * qty
    declared = payload.get("total")
    total = parse_money(declared) if declared is not None else computed
    if declared is not None and abs(total - computed) > Decimal("0.01"):
        raise OrderError(f"total mismatch: declared {total}, items sum {computed}")
    return Order(
        external_id=external_id, customer_name=name, phone=phone, items=items,
        total=total, currency=str(payload.get("currency") or "YER").upper(),
        city=str(payload.get("city") or "").strip(),
        notes=str(payload.get("notes") or "").strip(),
    )


def verify_signature(body: bytes, signature: str, secret: str) -> bool:
    """Constant-time check of an ``sha256=<hex>`` HMAC webhook signature."""
    if not secret or not signature:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def backoff_seconds(attempt: int, base: float = 2.0, cap: float = 300.0) -> float:
    """Exponential backoff for retry attempt 1..N (2, 4, 8, ... capped)."""
    return min(cap, base * (2 ** max(0, attempt - 1)))


def notification_text(order: Order, status_ar: str = "تم استلام طلبك") -> str:
    lines = [f"مرحباً {order.customer_name}، {status_ar} ✅",
             f"رقم الطلب: {order.external_id}"]
    for item in order.items:
        lines.append(f"• {item['title']} × {item['qty']}")
    lines.append(f"الإجمالي: {order.total} {order.currency}")
    if order.city:
        lines.append(f"مدينة التوصيل: {order.city}")
    lines.append("سنوافيك بتحديثات الشحن هنا. شكراً لثقتك بنا.")
    return "\n".join(lines)


class OrderStore:
    """SQLite idempotency + delivery ledger. One row per external order id."""

    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS orders(
                 external_id TEXT PRIMARY KEY, payload TEXT NOT NULL,
                 status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                 last_error TEXT DEFAULT '', created_at REAL NOT NULL,
                 updated_at REAL NOT NULL)""")
        self.db.commit()

    def claim(self, order: Order) -> bool:
        """Insert if new. Returns False when this order was already seen."""
        now = time.time()
        cur = self.db.execute(
            "INSERT OR IGNORE INTO orders VALUES (?,?,?,?,?,?,?)",
            (order.external_id, json.dumps(order.as_dict(), ensure_ascii=False),
             "received", 0, "", now, now))
        self.db.commit()
        return cur.rowcount == 1

    def mark(self, external_id: str, status: str, error: str = "") -> None:
        self.db.execute(
            "UPDATE orders SET status=?, attempts=attempts+1, last_error=?, "
            "updated_at=? WHERE external_id=?",
            (status, error, time.time(), external_id))
        self.db.commit()

    def get(self, external_id: str) -> Optional[dict]:
        row = self.db.execute("SELECT * FROM orders WHERE external_id=?",
                              (external_id,)).fetchone()
        return dict(row) if row else None

    def stats(self) -> dict:
        rows = self.db.execute(
            "SELECT status, COUNT(*) n FROM orders GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}


@dataclass
class SyncEngine:
    """Orchestrates one webhook delivery end to end.

    ``deliver`` is injected (HTTP POST to an ERP, a WhatsApp API call, a
    queue publish...) so the engine is testable without any network.
    ``sleep`` is injected so retry tests run instantly.
    """
    secret: str
    store: OrderStore
    deliver: Callable[[Order], None]
    sleep: Callable[[float], None] = field(default=time.sleep)
    max_attempts: int = MAX_ATTEMPTS

    def handle_webhook(self, body: bytes, signature: str) -> dict:
        if not verify_signature(body, signature, self.secret):
            return {"ok": False, "status": "rejected", "reason": "bad signature"}
        try:
            payload = json.loads(body.decode("utf-8"))
            order = normalise_order(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return {"ok": False, "status": "rejected", "reason": f"bad json: {exc}"}
        except OrderError as exc:
            return {"ok": False, "status": "rejected", "reason": str(exc)}
        if not self.store.claim(order):
            return {"ok": True, "status": "duplicate",
                    "order_id": order.external_id,
                    "detail": "already processed; no second delivery"}
        last_error = ""
        for attempt in range(1, self.max_attempts + 1):
            try:
                self.deliver(order)
                self.store.mark(order.external_id, "delivered")
                return {"ok": True, "status": "delivered",
                        "order_id": order.external_id, "attempts": attempt,
                        "notification": notification_text(order),
                        "notify_phone": order.phone}
            except Exception as exc:  # downstream failure: retry with backoff
                last_error = str(exc)
                self.store.mark(order.external_id, "retrying", last_error)
                if attempt < self.max_attempts:
                    self.sleep(backoff_seconds(attempt))
        self.store.mark(order.external_id, "dead_letter", last_error)
        return {"ok": False, "status": "dead_letter",
                "order_id": order.external_id, "attempts": self.max_attempts,
                "reason": last_error}
