"""Words that the AI is still writing look the way they will in the end (draft.py, and the reports in diary.py)."""
import json
import re

import pytest

from deskmemory import diary
from deskmemory.draft import tidy
from test_chat_ui_memory import _desktop
from test_phone_ui import browser, playwright  # noqa: F401

DAY = {"day": "2026-11-25", "summary": "上午改了 `v3.docx`，核对了 **Harbor Line** 的报价 🎉👩‍💻。\n下午看了 C:\\plans\\new 和 \"预算\"（40HQ 周五装柜）。",
       "activities": [{"i": 0, "label": "x", "what": "\"summary\": \"y\""}], "open_loops": []}
WEEK = {"week_of": "2026-11-23", "done": ["Finished version 3 of the \"spring\" plan", "核对了 2 份报价，选了 Harbor Line"], "next": ["Ask Omar for it"]}


@pytest.mark.parametrize("ascii_only", [True, False])
@pytest.mark.parametrize("fence", ["", "```json\n"])
def test_a_report_can_be_read_at_every_point(ascii_only, fence):
    def seen(report):
        reply = fence + json.dumps(report, ensure_ascii=ascii_only, indent=1 if fence else None)
        return [diary.so_far(reply[:n]) for n in range(len(reply) + 1)]

    def begins(part, whole):
        """`part` is the beginning of `whole` and doesn't end in the middle of a word."""
        return whole.startswith(part) and (part == whole or not re.search(r"[!-~]\Z", part) or whole[len(part)].isspace() or whole[len(part)] > "\u3000")

    plain = [re.sub("[*`]", "", x.get("summary", "")) for x in seen(DAY)]
    whole = re.sub("[*`]", "", DAY["summary"])
    assert all(begins(x, whole) for x in plain) and plain == sorted(plain, key=len) and len(set(plain)) > 25
    ended = [x["summary"] for x in seen(DAY) if x.get("ended")]
    assert set(ended) == {DAY["summary"]} and len(ended) > 50

    for key in ("done", "next"):
        for rows in (x.get(key, []) for x in seen(WEEK)):
            assert rows[:-1] == WEEK[key][:len(rows)][:-1] and all(begins(x, y) for x, y in zip(rows, WEEK[key]))
    assert seen(WEEK)[-1] == {key: WEEK[key] for key in ("done", "next")}


def test_nothing_private_shows_in_a_report():
    said = diary.so_far('{"day": "2026-11-25", "summary": "You paid with 4111 1111 1111 1111 and then')["summary"]
    assert said.startswith("You paid with ") and "4111" not in said
    assert diary.so_far("") == diary.so_far("I can't do that.") == diary.so_far('{"summary": null, "done": "x"}') == {}


ANSWER = """## 上午 Morning
**Harbor Line** 的报价是 *最低的*，见 `v3.docx` 和 [报价单](https://example.com/a/b?x=1) [#12]。

1. 第一步：打开 `config.json`
2. 第二步：**保存** 文件

- 点一：**加粗** 与 `code`，**`y`、z** 好
- 点二：2 * 3 * 4 = 24
  - 小点 *斜 体*

**Files:**
- `a_b.txt`

| 供应商 | 价格 | 备注 |
|---|---:|---|
| Harbor Line | **$48,000** | 含税 |
| North Port | $52,300 | `不含` |

```python
def f(x):  # **not bold** | no table
    return x ** 2
```

---

* one (see the second page of it)
* two ``` three

最后 ***很重要*** 的一句（见 [#13][#14]），完成。"""


def test_an_answer_never_shows_its_marks(browser, tmp_path):  # noqa: F811
    """Drawn by the page at every point, it is the beginning of the whole answer: no stars, and nothing goes away again."""
    with _desktop(browser, tmp_path) as (page, _):
        drawn = page.evaluate("""texts => texts.map(x => {
            const box = document.createElement("div");
            box.innerHTML = richText(x);
            return [box.textContent.replace(/[\\s\\u2060]+/g, ""), box.querySelectorAll(".ah").length];
        })""", [tidy(ANSWER[:n]) for n in range(len(ANSWER) + 1)])
    whole, titles = drawn[-1]
    for (text, _), (after, _) in zip(drawn, drawn[1:]):
        assert whole.startswith(text) and len(after) >= len(text), text[-40:]
    assert [n for _, n in drawn] == sorted(n for _, n in drawn) and titles == 2       # words in bold don't look like a title first
    assert len({text for text, _ in drawn}) > 200 and tidy(ANSWER) == ANSWER
