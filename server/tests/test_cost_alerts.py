"""Pure accounting tests. No network, database or live billing."""
import pytest

from server import cost_alerts as costs


PRO = {"name": "pro", "why": "paid"}
MAX = {"name": "max", "why": "paid"}


def test_intro_checkout_and_invoice_match_and_drop_personal_fields():
    checkout = {"amount_subtotal": 1699, "amount_total": 899, "customer_email": "private@example.com"}
    line = {"amount": 1699, "discount_amounts": [{"amount": 800}]}
    invoice = {"amount_paid": 899, "lines": {"data": [line]}, "total_excluding_tax": 899}
    info = costs.receipt(checkout, 1699)
    assert info == costs.receipt(invoice, 1699, line) == {"paid_cents": 899, "revenue_cents": 899}
    assert costs.budget(PRO, {"cost_receipt": info}) == 8_366_360
    assert costs.receipt({"amount_paid": 899}, 1699) == info


def test_tax_is_not_income_and_legacy_discount_is_applied_once():
    checkout = {"amount_total": 999, "total_details": {"amount_tax": 100}}
    invoice = {"amount_paid": 999, "total_discount_amounts": [{"amount": 800}],
               "total_excluding_tax": 899, "lines": {"data": [{"amount": 1699}]}}
    info = costs.receipt(checkout, 1699)
    assert costs.receipt(invoice, 1699) == info
    assert costs.budget(PRO, {"cost_receipt": info}) == 8_330_360


def test_plan_fee_allocations_no_double_annual_charge():
    assert costs.budget(PRO) == 16_078_360
    assert costs.budget(MAX) == 96_100_000
    assert costs.budget(PRO, {"billing_cycle": "year"}) == 14_425_360
    assert costs.budget(dict(MAX, billing_cycle="year")) == 85_771_000
    assert costs.budget(dict(MAX, max_size=200)) == 192_500_000
    assert costs.budget(dict(MAX, max_size=500, billing_cycle="year")) == 428_955_000
    assert costs.budget(dict(MAX, why="admin")) is None
    assert costs.budget(dict(PRO, why="comped")) is None
    assert costs.budget({"name": "welcome"}) is None
    assert costs.receipt({"amount_total": 899, "currency": "eur"}, 1699) is None
    assert costs.receipt({"amount_total": True}, 1699) is None
    assert costs.receipt({}, 1699) is None


def test_credit_for_unused_pro_time_is_payment_not_a_max_discount():
    row = {"amount": 10000}
    inv = {"amount_paid": 9102, "lines": {"data": [{"amount": -898}, row]}, "total": 9102}
    info = costs.receipt(inv, 10000, row)
    assert info == {"revenue_cents": 10000, "paid_cents": 9102}
    assert costs.budget(MAX, {"cost_receipt": info}) == 96_423_280
    # A prior annual credit can cover a whole month of Max.
    inv.update(amount_paid=0, total=-2000)
    inv["lines"]["data"][0]["amount"] = -12000
    assert costs.budget(MAX, {"cost_receipt": costs.receipt(inv, 10000, row)}) == 100_000_000
    balance = {"amount_paid": 0, "starting_balance": -15000, "total_excluding_tax": 10000}
    assert costs.budget(MAX, {"cost_receipt": costs.receipt(balance, 10000)}) == 100_000_000


def test_subscription_share_and_threshold():
    assert costs.charge_micros(0.005) == 5000
    assert costs.charge_micros(0.0286, 40, 10) == 21450
    assert costs.charge_micros(0.0286, 40, 40) == 0
    assert costs.crossed(44, None) == 0
    assert costs.crossed(44, 45) == 0
    assert costs.crossed(45, 45) == 100
    assert costs.crossed(50, 45, 100) == 0
    zero = costs.budget(PRO, {"cost_receipt": costs.receipt({"amount_total": 0}, 1699)})
    assert zero == 0 and not costs.crossed(0, zero) and costs.crossed(1, zero) == 100


def test_alert_redaction_and_estimate_basis(monkeypatch):
    monkeypatch.setenv("RELAY_SECRET", "test-secret")
    user = "private@example.com"
    code = costs.user_code(user)
    assert code == costs.user_code(" Private@example.com ")
    notice = " ".join(costs.message(user, PRO, "sub_private", 16_100_000, costs.budget(PRO)))
    assert code in notice and "标准价格" in notice and "$16.1000" in notice
    assert all(value not in notice for value in [user, "private", "sub_private", "test-secret"])
    plan = dict(PRO, credit_start=1767225600, credit_end=1769904000)
    notice = " ".join(costs.message(user, plan, "sub_private", 16_100_000, costs.budget(PRO),
                                    {"cost_receipt": {"paid_cents": 1699}}))
    assert "订阅收据" in notice and "UTC" in notice and "sub_private" not in notice
    monkeypatch.delenv("RELAY_SECRET")
    with pytest.raises(RuntimeError):
        costs.user_code(user)


@pytest.mark.parametrize("event", [
    {"amount_total": 899, "total_details": "unexpected"},
    {"amount_paid": 899, "total_discount_amounts": 800},
    {"amount_paid": 899, "lines": {"data": [None]}},
    {"amount_paid": 899, "lines": {"has_more": True}},
])
def test_optional_cost_facts_cannot_block_fulfillment(event):
    assert costs.receipt(event, 1699) is None
