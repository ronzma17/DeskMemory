import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "ask_eval", Path(__file__).resolve().parent.parent / "tools" / "ask_eval.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


def test_grading_rules():
    q = {"expect": ["ZIMUSNH1", "jasper"], "reject": ["ZIMUSNH9"]}
    assert ev.grade("ZIMUSNH1 on JASPER 9E [#3]", q) == "PASS"
    assert ev.grade("ZIMUSNH1 only", q) == "FAIL"
    assert ev.grade("ZIMUSNH1 JASPER and ZIMUSNH9", q) == "FAIL"
    assert ev.grade("没有找到", {"any": ["没有", "没找到"]}) == "PASS"
    assert ev.grade("anything", {"expect": []}) == "?"
    assert ev.QFILE.parent == Path(ev.ROOT).parent        # never inside the repo
