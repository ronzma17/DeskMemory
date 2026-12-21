"""Check the fixture and grading rules independently of a specific search revision."""

import pytest

from tools.benchmark_recall import Case, benchmark, evaluate, manual_scores, summarize


def test_recall_fixture_has_separate_denominators():
    report = benchmark(rounds=1)
    assert report["counts"] == {
        "files": 15, "messages": 15, "orders": 20, "web": 10,
        "archive": 15, "question": 15, "absent": 10,
    }
    assert len({r["id"] for r in report["details"]}) == report["cases"] == 100
    assert report["direct"]["n"] == 75
    assert report["direct_plus_hints"]["n"] == 90
    assert report["groups"]["files"]["top3"] == 15
    assert report["groups"]["web"]["top3"] == 10
    assert report["absence"]["n"] == 10
    assert report["manual_ai"]["question"]["fraction_correct"] is None
    assert report["manual_ai"]["absent"]["graded"] == 0
    assert report["warm_api_ms"]["timed_calls"] == 100
    covers = report["covers"]
    assert covers["native_rows"] <= covers["matching"] <= covers["available"] == 62
    assert covers["native_order_rows"] <= covers["orders_with_amount"] == 20


def test_suggestions_and_nearby_frames_do_not_count_as_exact_evidence():
    case = Case("orders", "GLDU3701047", "USD 740.50", (7,))
    response = {"hits": [], "suggestions": [
        {"id": 6, "image": "full"}, {"id": 7, "image": "", "near": {"id": 8}},
    ]}
    detail = evaluate(None, case, response, {8: b"other"})
    assert detail["suggested"] and detail["rank"] == 2
    assert detail["unrelated_cover"] and not detail["matching_cover"]
    score = summarize([{"id": "orders-01", **detail}])
    assert score["top3"] == 1 and score["exact_top3"] == 0
    assert evaluate(None, Case("absent", "missing", ""), response, {}) == {
        "false_hit": False, "false_suggestion": True,
    }


def test_manual_grades_require_a_boolean_for_a_known_question():
    rows = [{"id": "question-01", "question": "Which invoice?"},
            {"id": "absent-01", "question": "Any records?"}, {"id": "web-01"}]
    assert manual_scores(rows, {"question-01": True})["question"]["graded"] == 1
    assert manual_scores(rows, {"absent-01": False})["absent"]["fraction_correct"] == 0
    for grades in ({"question-01": 1}, {"absent-02": True}, {"web-01": False}, []):
        with pytest.raises(ValueError):
            manual_scores(rows, grades)
