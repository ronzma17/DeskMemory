"""Selection only. Protection and filesystem checks belong to the retention planner."""
from __future__ import annotations

import sqlite3

import pytest

from deskmemory import keyframes
from deskmemory.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "screenmemory.db", bytes(range(32)))
    try:
        yield s
    finally:
        s.close()


def frame(store, ts, text="", title="Sheet", cost=100_000, dhash="0" * 64):
    app = "editor"
    cid = store.add(ts=ts, image_path=f"shots/{ts}.webp.enc", dhash=dhash, app=app,
                    window_title=title, size=(3840, 2160), text=text)
    return cid, ts, app, title, dhash, cost


def test_change_at_end_of_dense_table_is_not_lost(store):
    body = "\n".join(f"Row {i}    ${i}.31" for i in range(160))
    frames = [frame(store, i, body + "\nTotal $" + amount)
              for i, amount in enumerate(("532.12", "532.13", "532.12", "532.12"))]
    assert keyframes.select(store.conn, frames, 100_000) == {frames[1][0]}
    assert keyframes.select(store.conn, frames, 200_000) == {frames[0][0], frames[1][0]}


@pytest.mark.parametrize("alert", ["付款失败", "ERROR 409", "已确认", "Booking AB1234567", "2026/12/19"])
def test_brief_signal_over_idle_content(store, alert):
    frames = [frame(store, i, text) for i, text in enumerate(("Waiting", alert, "Waiting"))]
    assert keyframes.select(store.conn, frames, 100_000) == {frames[1][0]}


def test_unread_badges_do_not_split_the_window_and_stable_edit_beats_draft(store):
    frames = [frame(store, i, text, title=f"({i}) Inbox") for i, text in enumerate(
        ("Draft", "Draft", "Shipping update ready", "Shipping update ready"))]
    assert keyframes.select(store.conn, frames, 100_000) == {frames[-1][0]}
    assert len(keyframes.select(store.conn, frames, 800_000)) == 2


def test_real_times_and_distinct_windows_keep_their_evidence(store):
    frames = [frame(store, 1, "Meeting 15:00"), frame(store, 2, "Meeting 16:00"),
              frame(store, 3, "Meeting 16:00", title="Other document")]
    assert keyframes.select(store.conn, frames, 300_000) == {r[0] for r in frames}


def test_stable_visual_reserve_and_legacy_hashes(store):
    frames = [frame(store, i, "\n".join(f"Order AB{i}{j:05}" for j in range(20)))
              for i in range(14)]
    slides = [frame(store, 20 + i, title="Slides", dhash=signature) for i, signature in enumerate(
        ("0" * 64, "0" * 63 + "1", "f" * 64, "f" * 63 + "e"))]
    ids = keyframes.select(store.conn, frames + slides, 1_700_000)
    assert len(ids & {x[0] for x in slides[:2]}) == len(ids & {x[0] for x in slides[2:]}) == 1
    assert len(ids) <= 17
    malformed = frame(store, 25, title="Old import", dhash="unknown")
    assert keyframes.select(store.conn, [malformed], 100_000) == {malformed[0]}


def test_one_busy_hour_does_not_crowd_out_a_later_window(store):
    rich = "\n".join(f"Invoice INC{i:06}" for i in range(60))
    frames = [frame(store, 10, rich, cost=120_000), frame(store, 20, "Summary", cost=90_000),
              frame(store, 1900, "Dispatch confirmation", cost=110_000)]
    # The first entry would leave insufficient space for the next half hour.
    assert keyframes.select(store.conn, frames, 200_000) == {frames[1][0], frames[2][0]}


def test_budget_and_read_only_contract(store):
    frames = [frame(store, i, f"CONFIRMED ${i}.01", cost=cost)
              for i, cost in enumerate((0, -20, 10_000, 20_000, 30_000, 100_000))]
    before = store.conn.total_changes
    for budget in (-100, 0, 9_999, 10_000, 39_999, 70_000):
        ids = keyframes.select(store.conn, frames, budget)
        assert ids == keyframes.select(store.conn, frames, budget)
        assert ids <= {x[0] for x in frames[2:]}
        assert sum(x[-1] for x in frames if x[0] in ids) <= max(budget, 0)
        assert bool(ids) == (budget >= 10_000)
    assert store.conn.total_changes == before


def test_large_batch_uses_bounded_queries_and_read_errors_propagate(store):
    frames = [frame(store, i, "Identical page") for i in range(270)]

    class CountQueries:
        queries = 0

        def __getattr__(self, name):
            return getattr(store.conn, name)

        def execute(self, sql, args=()):
            self.queries += 1
            assert sql.lstrip().upper().startswith(("SELECT ", "BEGIN", "COMMIT"))
            assert len(args) <= 999
            return store.conn.execute(sql, args)

    counted = CountQueries()
    assert keyframes.select(counted, frames, 1_000_000) == {frames[0][0]}
    assert 1 <= counted.queries <= 12     # two batches
    broken = sqlite3.connect(":memory:")
    try:
        with pytest.raises(sqlite3.OperationalError):
            keyframes.select(broken, frames, 1_000_000)
    finally:
        broken.close()


def test_mail_50_pictures_keep_received_attachment_and_actual_send(store):
    head = "From: Project manager\nSubject: July review\nPlease send your quote.\nInbox\nSent\n"
    body = "I have attached the newest revision of your quote."
    rows = [head]
    for i in range(1, 49):
        rows.append(head + "Reply: " + body[:i] + ("\nquote.pdf" if i >= 23 else ""))
    rows.append(head + "Message sent.")
    frames = [frame(store, i * 3, text, title=f"({i}) Inbox") for i, text in enumerate(rows)]
    assert len(frames) == 50
    assert keyframes.select(store.conn, frames, 300_000) == {frames[i][0] for i in (0, 23, 49)}
    assert len(keyframes.select(store.conn, frames, 5_000_000)) <= 5


@pytest.mark.parametrize("label", [
    "Mark as paid", "Send", "Save", "Sent items", "Inbox · Sent", "Show completed",
    "Sent mail", "View all errors", "标记为已付款", "显示已完成", "收件箱 • 已发送",
])
def test_controls_are_not_workflow_outcomes(label):
    assert keyframes.signal(label) == ""


@pytest.mark.parametrize("outcome", [
    "Payment succeeded", "Build passed", "Changes saved", "Order submitted", "Message delivered",
    "付款失败", "订单已发货", "邮件已发送", "文件已保存", "交易已取消",
    "Mark as paid | Payment declined", "显示已完成 · 上传失败", "已发送邮件给客户",
])
def test_confirmations_beat_commands_and_repeated_status_uses_one_picture(store, outcome):
    assert keyframes.signal(outcome) == "result"
    base = "Order AB12345\nInvoice amount $10.67\nReceipt data\n"
    before = "Mark as paid\nShow completed\nView all errors\nSend\nSave"
    frames = [frame(store, i, base + text) for i, text in enumerate((before, outcome, outcome))]
    assert keyframes.select(store.conn, frames, 100_000) == {frames[-1][0]}
    ids = keyframes.select(store.conn, frames, 300_000)
    assert ids == {frames[0][0], frames[-1][0]}


def test_both_failure_and_success_survive_one_transaction(store):
    statuses = ("Make a payment", "Payment failed", "Payment confirmed", "Payment confirmed")
    frames = [frame(store, i, "Booking AB11233\nAmount $234.00\n" + status)
              for i, status in enumerate(statuses)]
    assert keyframes.select(store.conn, frames, 200_000) == {frames[1][0], frames[-1][0]}


def test_updated_price_survives_a_long_reply(store):
    head = "发件人：采购部\n报价明细\n"
    body = "我们已和厂家核实数量，请按这个报价处理。"
    parts = ["报价￥230"] + ["报价￥230\n" + body[:i] for i in range(1, 8)]
    parts += ["报价￥235\n" + body[:i] for i in range(8, len(body) + 1)]
    parts.append("邮件已发送")
    frames = [frame(store, i, head + text) for i, text in enumerate(parts)]
    chosen = keyframes.select(store.conn, frames, 300_000)
    assert {frames[0][0], frames[-1][0]} <= chosen
    assert len(chosen & {f[0] for f in frames[8:-1]}) == 1


@pytest.mark.parametrize("words", [
    "Please review the expense report for next week.",
    "def compute_total(items, expenses):",
    "请检查本周的账单并确认附加文件。",
])
def test_a_growing_line_prefers_the_final_edit_even_with_spurious_repeats(store, words):
    frames = [frame(store, i, "Draft\n" + words[:i]) for i in range(1, len(words) + 1)]
    assert keyframes.select(store.conn, frames, 100_000) == {frames[-1][0]}
    assert keyframes.select(store.conn, frames, 50_000_000) == {frames[0][0], frames[-1][0]}


def test_number_edits_visual_changes_and_long_gaps_do_not_look_like_typing(store):
    samples = [(0, "quantity 1", "0"), (5, "quantity 10", "0"), (10, "quantity 100", "0"),
               (15, "Proposal", "0"), (20, "Proposal A", "f"), (25, "Proposal AB", "0"),
               (30, "Revised", "0"), (35, "Revised title", "0"), (110, "Revised title here", "0")]
    frames = [frame(store, ts, text, dhash=bits * 64) for ts, text, bits in samples]
    assert keyframes.select(store.conn, frames, 1_000_000) == {f[0] for f in frames}


def test_short_hashes_do_not_hide_visual_changes_under_a_growing_caption(store):
    frames = [frame(store, i, "New slide"[:i], dhash=bits)
              for i, bits in enumerate(("00", "ff", "00"), 1)]
    assert keyframes.select(store.conn, frames, 1_000_000) == {f[0] for f in frames}


def test_recurring_result_on_new_receipts_and_expensive_quiet_quarters(store):
    frames, important = [], set()
    outcomes = ("Payment approved", "Message sent", "Build failed", "File saved")
    for quarter in range(16):
        for step in range(10):
            ts = 900 * quarter + 5 * step
            text = f"Invoice AB{10000 + 10 * quarter + step} $99.34"
            status = quarter % 2 == 0 and step == 4
            if status:
                text += "\n" + outcomes[(quarter // 2) % len(outcomes)]
            cost = 200_000 if status else 160_000 if quarter % 2 else 60_000
            frames.append(frame(store, ts, text, cost=cost, title=f"Tab {step % 3}"))
            if status:
                important.add(frames[-1][0])
    chosen = keyframes.select(store.conn, frames, 8_000_000)
    assert important <= chosen
    assert {ts // 900 for cid, ts, *_ in frames if cid in chosen} == set(range(16))
    assert sum(row[-1] for row in frames if row[0] in chosen) <= 8_000_000


@pytest.mark.parametrize("line", ["Payment approved", "邮件已发送", "File saved"])
def test_a_clock_does_not_create_new_confirmations(store, line):
    frames = [frame(store, i, f"Invoice AB45678 $9.51\n{line} 13:52:{i:02}\n13:52:{i:02}")
              for i in range(20)]
    assert len(keyframes.select(store.conn, frames, 3_000_000)) == 1


def test_repeated_sidebars_do_not_displace_a_single_failure(store):
    frames = []
    for i in range(100):
        text = f"Invoice AB{12000+i}\nSent\nMark as paid\nShow completed\nFile saved"
        if i == 75:
            text += "\nPayment failed"
        frames.append(frame(store, i, text, cost=175_000 if i == 75 else 60_000))
    selected = keyframes.select(store.conn, frames, 1_500_000)
    assert frames[75][0] in selected


def test_different_context_after_a_gap_with_same_confirmation(store):
    frames = [frame(store, i * 250, f"{subject}\nMessage sent", cost=180_000)
              for i, subject in enumerate(("Re: service", "Re: expenses", "Re: service"))]
    chosen = keyframes.select(store.conn, frames, 2_000_000)
    assert len(chosen) == 2 and frames[1][0] in chosen


def test_mixed_displays_favor_fine_print_without_overrunning_actual_bytes(store):
    small, large = frames = [frame(store, i, "Invoice 1001", cost=100_000 + i * 5000) for i in range(2)]
    sizes = {small[0]: 1920*1080, large[0]: 3840*2160}
    ordinary = keyframes.select(store.conn, frames, 110_000)
    assert ordinary == {small[0]}
    assert keyframes.select(store.conn, frames, 110_000, pixels=sizes) == {large[0]}
    assert keyframes.select(store.conn, frames, 103_000, pixels=sizes) == {small[0]}
    for resolution in sizes.values():
        assert keyframes.select(store.conn, frames, 110_000, pixels=dict.fromkeys(sizes, resolution)) == ordinary


def test_brief_failure_still_beats_an_ordinary_uhd_frame(store):
    frames = [frame(store, i, text) for i, text in enumerate(("Invoice 1234", "Invoice 1234\nPayment failed"))]
    sizes = {frames[0][0]: 3840*2160, frames[1][0]: 1920*1080}
    assert keyframes.select(store.conn, frames, 100_000, pixels=sizes) == {frames[1][0]}


def test_small_budget_keeps_distinct_receipts_and_quiet_periods(store):
    # 4.32 MB for short confirmations on a long day. A 4 MB result pool
    # loses the last expensive confirmation to much cheaper nearby drafts.
    frames, receipts = [], set()
    for quarter in range(60):
        for j in range(8):
            done = j == 2 and quarter % 2 == 0
            label = f"Invoice AB{30000 + quarter * 8 + j} $99.34"
            if done:
                label += "\nPayment approved"
            row = frame(store, 900 * quarter + 5 * j, label, title=f"Page {j}",
                        cost=144_000 if done else 40_000)
            frames.append(row)
            if done:
                receipts.add(row[0])
    selected = keyframes.select(store.conn, frames, 20_000_000)
    assert len(receipts) == 30 and receipts <= selected
    assert {r[1] // 900 for r in frames if r[0] in selected} == set(range(60))
    assert sum(r[-1] for r in frames if r[0] in selected) <= 20_000_000
