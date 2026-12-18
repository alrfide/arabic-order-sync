"""End-to-end local demo: signed webhook -> flaky downstream -> delivered,
then the same webhook again -> duplicate ignored. Run: python3 examples/demo.py"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from order_sync import OrderStore, SyncEngine, sign  # noqa: E402

payload = json.loads((Path(__file__).parent / "sample_webhook.json")
                     .read_text(encoding="utf-8"))
raw = json.dumps(payload, ensure_ascii=False).encode()
attempts = {"n": 0}


def flaky_downstream(order):
    attempts["n"] += 1
    if attempts["n"] == 1:
        raise ConnectionError("ERP temporarily unavailable (simulated)")
    print(f"  downstream accepted order {order.external_id}")


engine = SyncEngine(secret="demo-secret", store=OrderStore(),
                    deliver=flaky_downstream, sleep=lambda s: print(f"  retry in {s:.0f}s (simulated)"))
print("1) first webhook:")
print(json.dumps(engine.handle_webhook(raw, sign(raw, "demo-secret")),
                 ensure_ascii=False, indent=2))
print("2) same webhook resent by the store (retry):")
print(json.dumps(engine.handle_webhook(raw, sign(raw, "demo-secret")),
                 ensure_ascii=False, indent=2))
print("3) forged webhook:")
print(engine.handle_webhook(raw, "sha256=forged"))
print("ledger:", engine.store.stats())
