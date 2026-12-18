"""Stdlib HTTP adapter: POST /webhook/orders, GET /health, GET /stats.

Run:  WEBHOOK_SECRET=change-me python3 src/server.py [port]
The demo downstream simply logs the order; replace ``deliver`` with a real
ERP/CRM/WhatsApp API call in production.
"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from order_sync import OrderStore, SyncEngine  # noqa: E402

STORE = OrderStore(os.environ.get("ORDER_DB", "orders.db"))


def deliver(order):
    print(f"[deliver] {order.external_id} -> {order.customer_name} "
          f"{order.total} {order.currency}", flush=True)


ENGINE = SyncEngine(secret=os.environ.get("WEBHOOK_SECRET", "dev-secret"),
                    store=STORE, deliver=deliver)


class Handler(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"ok": True, "service": "arabic-order-sync"})
        elif self.path == "/stats":
            self._json(200, {"ok": True, "orders_by_status": STORE.stats()})
        else:
            self._json(404, {"ok": False, "reason": "not found"})

    def do_POST(self):
        if self.path != "/webhook/orders":
            return self._json(404, {"ok": False, "reason": "not found"})
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        result = ENGINE.handle_webhook(body, self.headers.get("X-Signature", ""))
        code = 200 if result["ok"] else (401 if result["reason"] == "bad signature" else 422)
        self._json(code, result)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    print(f"arabic-order-sync listening on http://127.0.0.1:{port}")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
