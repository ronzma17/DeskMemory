"""Exercise refund cancellation failure and replay without contacting Stripe."""
import unittest
from unittest.mock import patch

from server import relay as r


class RefundRetryTest(unittest.TestCase):
    def setUp(self):
        self.db = r.Usage(":memory:")
        self.addCleanup(self.db.db.close)
        self.db.set_account("stripe:cus_a", {"user": "demo"})
        self.db.set_account("demo", {"stripe_sub": "sub_a", "paid_invoice": "in_a",
                                     "until": 900, "plan": "pro", "why": "paid"})
        self.invoice = {"subscription": "sub_a", "customer": "cus_a"}

    def refund(self, cancel, status="active", now=100):
        def lookup(path):
            if path == "invoices/in_a":
                return self.invoice
            self.assertEqual(path, "subscriptions/sub_a")
            return {"id": "sub_a", "status": status}

        with patch.object(r, "usage", self.db), patch.object(r, "stripe_get", lookup), \
                patch.object(r, "stripe_api", side_effect=cancel):
            return r._sub_refunded({"invoice": "in_a", "amount": 899, "amount_refunded": 899}, "pi", now)

    def test_retry_then_lost_response(self):
        with self.assertRaises(r.HTTPException) as err:
            self.refund(r.HTTPException(503, "timeout"))
        self.assertEqual(err.exception.status_code, 503)
        self.assertEqual(self.db.get_account("demo")["until"], 900)
        self.refund(r.HTTPException(503, "timeout"), "canceled")
        self.refund(r.HTTPException(502, "already canceled"), "canceled", now=200)
        self.assertEqual(self.db.get_account("demo")["until"], 100)
        self.assertTrue(self.db.get_account("demo")["ended"])
        self.assertEqual(self.db.get_account("demo")["refunded_term"],
                         {"sub": "sub_a", "invoice": "in_a", "at": 100})

    def test_deleted_webhook_arrives_before_the_refund_handler(self):
        old = self.db.get_account("demo")
        self.db.set_account("demo", dict(old, ended=True, until=88))
        self.refund(lambda *args: {"status": "canceled"})
        acct = self.db.get_account("demo")
        self.assertEqual(acct["until"], 88)
        self.assertEqual(acct["refunded_term"], {"sub": "sub_a", "invoice": "in_a", "at": 100})

    def test_replacement_is_not_revoked(self):
        def replace(path, form, method):
            self.db.set_account("demo", {"stripe_sub": "sub_new", "until": 1000})
            return {"status": "canceled"}
        self.refund(replace)
        self.assertEqual(self.db.get_account("demo"), {"stripe_sub": "sub_new", "until": 1000})
