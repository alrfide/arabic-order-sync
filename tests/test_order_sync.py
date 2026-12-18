import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from order_sync import (  # noqa: E402
    OrderError, OrderStore, SyncEngine, backoff_seconds, normalise_order,
    normalise_phone, notification_text, sign, verify_signature)

SECRET = "test-secret"
PAYLOAD = {
    "id": "ORD-1001", "customer_name": "  أحمد   الشامي ",
    "phone": "٠٧٧١ ٢٣٤ ٥٦٧", "city": "ذمار",
    "items": [{"title": "فيتامين سي", "qty": "٢", "price": "1500"},
              {"title": "كمامة طبية", "qty": 1, "price": "500.50"}],
    "total": "3500.50", "currency": "yer",
}


def body(payload=PAYLOAD):
    return json.dumps(payload, ensure_ascii=False).encode()


class PhoneTests(unittest.TestCase):
    def test_arabic_digits_and_local_zero(self):
        self.assertEqual(normalise_phone("٠٧٧١٢٣٤٥٦٧"), "967771234567")

    def test_international_plus_and_00(self):
        self.assertEqual(normalise_phone("+967 771-234-567"), "967771234567")
        self.assertEqual(normalise_phone("00967771234567"), "967771234567")

    def test_bare_nine_digits_gets_country(self):
        self.assertEqual(normalise_phone("771234567"), "967771234567")

    def test_rejects_garbage(self):
        for bad in ["", "123", "abcdefghij"]:
            with self.assertRaises(OrderError):
                normalise_phone(bad)


class NormaliseTests(unittest.TestCase):
    def test_full_payload(self):
        order = normalise_order(PAYLOAD)
        self.assertEqual(order.customer_name, "أحمد الشامي")
        self.assertEqual(order.phone, "967771234567")
        self.assertEqual(order.total, Decimal("3500.50"))
        self.assertEqual(order.currency, "YER")
        self.assertEqual(order.items[0]["qty"], 2)

    def test_total_computed_when_absent(self):
        payload = {k: v for k, v in PAYLOAD.items() if k != "total"}
        self.assertEqual(normalise_order(payload).total, Decimal("3500.50"))

    def test_total_mismatch_rejected(self):
        with self.assertRaises(OrderError):
            normalise_order({**PAYLOAD, "total": "9999"})

    def test_missing_fields_rejected(self):
        for patch in [{"id": ""}, {"customer_name": ""}, {"items": []},
                      {"items": [{"title": "x", "qty": 0, "price": 1}]}]:
            with self.assertRaises(OrderError):
                normalise_order({**PAYLOAD, **patch})

    def test_notification_arabic(self):
        text = notification_text(normalise_order(PAYLOAD))
        self.assertIn("أحمد الشامي", text)
        self.assertIn("ORD-1001", text)
        self.assertIn("3500.50", text)


class SignatureTests(unittest.TestCase):
    def test_round_trip_and_tamper(self):
        raw = body()
        self.assertTrue(verify_signature(raw, sign(raw, SECRET), SECRET))
        self.assertFalse(verify_signature(raw + b" ", sign(raw, SECRET), SECRET))
        self.assertFalse(verify_signature(raw, sign(raw, "wrong"), SECRET))
        self.assertFalse(verify_signature(raw, "", SECRET))


class EngineTests(unittest.TestCase):
    def engine(self, deliver):
        return SyncEngine(secret=SECRET, store=OrderStore(),
                          deliver=deliver, sleep=lambda s: None)

    def test_delivered_once_then_duplicate_ignored(self):
        calls = []
        eng = self.engine(lambda o: calls.append(o.external_id))
        first = eng.handle_webhook(body(), sign(body(), SECRET))
        second = eng.handle_webhook(body(), sign(body(), SECRET))
        self.assertEqual(first["status"], "delivered")
        self.assertEqual(second["status"], "duplicate")
        self.assertEqual(calls, ["ORD-1001"])  # never delivered twice
        self.assertIn("تم استلام طلبك", first["notification"])

    def test_bad_signature_rejected_before_parsing(self):
        eng = self.engine(lambda o: None)
        result = eng.handle_webhook(body(), "sha256=deadbeef")
        self.assertEqual(result, {"ok": False, "status": "rejected",
                                  "reason": "bad signature"})

    def test_retries_then_succeeds(self):
        attempts = {"n": 0}

        def flaky(order):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise ConnectionError("downstream down")

        result = self.engine(flaky).handle_webhook(body(), sign(body(), SECRET))
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(result["attempts"], 3)

    def test_dead_letter_after_max_attempts(self):
        def always_down(order):
            raise ConnectionError("down")

        eng = self.engine(always_down)
        result = eng.handle_webhook(body(), sign(body(), SECRET))
        self.assertEqual(result["status"], "dead_letter")
        self.assertEqual(result["attempts"], 5)
        self.assertEqual(eng.store.stats(), {"dead_letter": 1})
        self.assertEqual(eng.store.get("ORD-1001")["last_error"], "down")

    def test_invalid_payload_rejected_not_stored(self):
        bad = body({**PAYLOAD, "total": "1"})
        eng = self.engine(lambda o: None)
        self.assertEqual(eng.handle_webhook(bad, sign(bad, SECRET))["status"],
                         "rejected")
        self.assertEqual(eng.store.stats(), {})

    def test_backoff_grows_and_caps(self):
        self.assertEqual([backoff_seconds(i) for i in (1, 2, 3, 4)],
                         [2.0, 4.0, 8.0, 16.0])
        self.assertEqual(backoff_seconds(20), 300.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
