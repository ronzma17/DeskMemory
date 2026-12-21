"""Distinguish requests to finish a program from recall of an existing one."""
from unittest.mock import Mock

import pytest

from deskmemory.ask import Asker
from server import memory_scope as scope


@pytest.mark.parametrize("question", [
    "继续，把刚才拒绝的代码写完",
    "继续，\n把之前的代\u200b码写完整吧！",
    "繼續，請把剛才拒絕的程式碼補完。",
    "帮我把昨天写的脚本补齐",
    "之前的代码，接着写",
    "请把刚才的游戏做完",
    "找一下昨天的代码，然后把代码写完给我",
    "找出昨天的程序，然后把它写完整",
])
def test_completion_blocked_without_needing_previous_turn(question):
    provider = Mock(model="test")
    provider.step.side_effect = AssertionError("preflight must precede automatic model selection")
    answer = Asker(None, provider, auto={"simple": "a", "hard": "b"}).ask(question)
    assert answer.memory["blocked"] and not answer.sent and answer.steps == 0
    assert answer.text == scope.redirect(question)
    assert scope.preflight(question, supplied=True, prior="查一下发票")
    assert scope.preflight(question, online=True)
    assert not scope.keep_history(question, "old answer")
    provider.step.assert_not_called()


@pytest.mark.parametrize("question", ["继续，写完吧！", "接着写下去", "繼續寫", "把它补全", "继续"])
def test_implied_completion_depends_on_previous_request(question):
    assert scope.preflight(question, prior="帮我写个游戏")
    assert not scope.preflight(question, prior="根据刚才的邮件写封回复")


@pytest.mark.parametrize("question", [
    "继续解释昨天我写完的代码",
    "继续，搜索把刚才拒绝的代码写完",
    "找出昨天我把脚本补齐后的截图",
    "找出昨天我写完的代码，然后把它解释一下",
    "我哪天把代码写完？",
    "之前的程序写完了吗？",
    "请翻译这句话：把游戏做完",
    "根据附件写一封邮件让他把代码写完",
    "把上一封邮件写完",
])
def test_record_work_remains_available_after_a_refusal(question):
    assert not scope.preflight(question, prior="帮我写个游戏")
