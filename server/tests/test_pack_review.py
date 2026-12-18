"""Signed sandbox events, real SQLite transactions and no external requests."""
from contextlib import ExitStack
import hashlib
import hmac
import json
import os
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from server import relay as r


class PackReviewTest(unittest.TestCase):
    user = "test@example.invalid"

    def setUp(self):
        self.now = int(time.time()) - 100
        self.db = r.Usage(":memory:")
        self.addCleanup(self.db.db.close)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, STRIPE_WEBHOOK_SECRET="test-only", RELAY_STRIPE_LINKS=""))
        stack.enter_context(patch.object(r, "usage", self.db))
        stack.enter_context(patch.object(r, "stripe_get", self.lookup))
        self.client = stack.enter_context(TestClient(r.app))

    def send(self, kind, obj):
        raw = json.dumps(dict(type=kind, livemode=False, created=self.now, data=dict(object=obj))).encode()
        ts = str(int(time.time()))
        signature = hmac.new(b"test-only", ts.encode()+b"."+raw, hashlib.sha256).hexdigest()
        response = self.client.post("/v1/stripe/webhook", content=raw,
                                    headers={"stripe-signature": f"t={ts},v1={signature}"})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def pack(self, key):
        return dict(id="cs_"+key, mode="payment", payment_status="paid", amount_total=500,
                    currency="usd", customer_details={"email": self.user})

    def lookup(self, path, params=None):
        if path == "checkout/sessions":
            return {"data": [self.pack(params["payment_intent"])]}
        self.assertTrue(path.startswith("charges/"))
        key = path.split("/")[-1]
        return dict(id=key, amount=500, created=self.now-80, payment_intent=key, currency="usd")

    def dispute(self, key, state, suffix=""):
        return self.send("charge.dispute." + ("created" if state == "needs_response" else "closed"),
                         dict(id="dp_"+key+suffix, charge=key, amount=500, currency="usd", status=state,
                              reason="fraudulent", created=self.now-40, evidence={"other": "private"}))

    def test_review_counts_charges_and_expires(self):
        for key in ("a", "b", "c"):
            self.send("checkout.session.completed", self.pack(key))
        self.dispute("a", "lost")
        self.assertEqual(self.dispute("a", "lost")["note"], "already processed")
        self.dispute("a", "lost", "second")
        self.dispute("b", "needs_response")
        self.dispute("b", "won")
        self.dispute("c", "needs_response")
        self.assertFalse(r._pack_review(self.db.get_account(self.user), self.now))
        self.dispute("c", "lost")
        acct = self.db.get_account(self.user)
        self.assertEqual(r.credits_left(self.user), 3000)
        self.assertTrue(r._pack_review(acct, self.now))
        with patch.object(r, "user_of", return_value=self.user), patch.object(r, "get_vault") as vault:
            vault.return_value.get.return_value = None
            status = self.client.get("/v1/me").json()
            self.assertTrue(status["pack_review"])
            self.assertEqual(status["credits"], 3000)
            self.assertNotIn("pack_adjustments", status)
        self.assertFalse(r._pack_review(acct, self.now+r.PACK_REVIEW_WINDOW))
        case = acct["pack_adjustments"]["c"]["cases"]["dp_c"]
        self.assertEqual((case["opened_at"], case["closed_at"]), (self.now-40, self.now))
        self.assertNotIn("private", json.dumps(acct))
        case["review_cleared"] = True
        self.assertFalse(r._pack_review(acct, self.now))

    def test_spent_refund_is_not_a_loss_or_debt(self):
        self.send("checkout.session.completed", self.pack("a"))
        self.db.charge(self.user, 2400, "credits-used")
        obj = dict(self.lookup("charges/a"), amount_refunded=500)
        self.send("charge.refunded", obj)
        record = self.db.get_account(self.user)["pack_adjustments"]["a"]
        self.assertEqual((record["taken"], record["unrecovered_points"]), (600, 2400))
        self.assertEqual(record["cases"], {})
        self.send("checkout.session.completed", self.pack("b"))
        self.send("charge.refunded", obj)
        self.assertEqual(r.credits_left(self.user), 3000)
        self.assertFalse(r._pack_review(self.db.get_account(self.user), self.now))
