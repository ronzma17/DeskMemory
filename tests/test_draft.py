"""Words that the AI is still writing look the way they will in the end (draft.py)."""
from deskmemory.draft import tidy
from test_chat_ui_memory import _desktop
from test_phone_ui import browser, playwright  # noqa: F401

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
