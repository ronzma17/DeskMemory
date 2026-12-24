"""Which web pages the AI may open, and how it sees addresses with random ids in them."""
import pytest

from deskmemory.addresses import Addresses, hide, of_chat
from deskmemory.redact import redact_for_ai

WECHAT = "https://mp.weixin.qq.com/s/Ab3dEfGh1jKlMn0pQrStUv"
DOCS = "https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789AbCdEf/edit#heading=h.1"


@pytest.mark.parametrize("url", [WECHAT, DOCS, "https://example.org/share?token=abcDEF123456"])
def test_an_address_masking_would_break_gets_a_name(url):
    assert redact_for_ai(url) != url                          # why it needs one
    chat = Addresses()
    text = chat.given(f"总结一下{url}这篇文章，还有 {url}.")
    name = hide(url)
    host = url.split("/")[2]
    assert name.startswith(f"https://{host}/[link ") and text == f"总结一下{name}这篇文章，还有 {name}."
    assert url not in text and redact_for_ai(text) == text == Addresses().given(f"总结一下{url}这篇文章，还有 {url}.")
    assert chat.real(f"见 [原文]({name})。") == f"见 [原文]({url})。"
    assert chat.page(name)[0] == chat.page(name[-13:])[0] == url.partition("#")[0]


def test_ordinary_addresses_and_text_stay_as_they_are():
    text = ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=120s https://zh.wikipedia.org/wiki/人工智能 "
            "(https://example.com/a_(b)), main.py, v1.0.4, me@example.com, 3.5元 https:// https://... 你好。")
    chat = Addresses()
    assert chat.given(text) == text == hide(text) and not chat.links
    assert chat.real("[link 3fa92c]") == "[link 3fa92c]"      # nothing of ours


def test_secrets_next_to_an_address_are_still_masked():
    text = Addresses().given("password: hunter2222 https://example.org/a 卡号 4111 1111 1111 1111")
    assert "hunter" not in text and "4111" not in text and "https://example.org/a" in text


@pytest.mark.parametrize("asked, opened", [
    ("https://example.com/post", "https://example.com/post"),
    ("http://www.example.com/post/#part", "https://example.com/post"),       # the same page, written another way
    ("example.net", "https://example.net"),
    ("https://example.net/", "https://example.net"),
    ("https://en.wikipedia.org/wiki/Ohm%27s_law", "https://en.wikipedia.org/wiki/Ohm's_law"),
    ("https://zh.wikipedia.org/wiki/人工智能", "https://zh.wikipedia.org/wiki/%E4%BA%BA%E5%B7%A5%E6%99%BA%E8%83%BD"),
    ("https://example.com/post?note=secret", ""),
    ("https://example.com/other", ""), ("https://example.com/", ""), ("https://zh.wikipedia.org/wiki", ""),
    ("https://example.com/[link 3fa92c]", ""), ("", ""), ("看看", ""),
    ("http://192.168.1.1/admin", ""), ("https://nas.local/x", "")])             # given, but not public
def test_only_what_the_user_gave_can_be_opened(asked, opened):
    chat = Addresses()
    chat.given("看看https://example.com/post这篇文章。What's on example.net's homepage? 'https://en.wikipedia.org/wiki/Ohm's_law'"
               " https://zh.wikipedia.org/wiki/人工智能讲了什么 http://192.168.1.1/admin https://nas.local/x")
    assert chat.page(asked) == (opened, False)


def test_pages_of_searches_answers_and_records():
    chat = of_chat([
        {"q": "看看 https://a.example.com/1", "file": "[Attached file: x.txt]\nhttps://b.example.com/2",
         "links": [WECHAT], "answer": f"在 https://c.example.com/3 和 {DOCS}，不在 https://a.example.com/1",
         "web": [{"query": "x", "sites": [{"title": "D", "url": "https://d.example.com/4"}]}, {"query": "y", "sites": []}]},
        {"q": "还有呢", "error": "x"}])
    for url in ("https://a.example.com/1", "https://b.example.com/2", "https://d.example.com/4", WECHAT):
        assert chat.page(url)[0] == url and chat.page(url)[1] is False
    for url in ("https://c.example.com/3", hide(DOCS)):       # the AI wrote it: only when the user agrees
        assert chat.page(url)[0] and chat.page(url)[1] is True
    assert chat.note("https://e.example.com/5", ask=True) == "https://e.example.com/5"
    assert chat.page("https://e.example.com/5") == ("https://e.example.com/5", True)
    chat.given("对，https://e.example.com/5")                   # now it's their own
    assert chat.page("https://e.example.com/5") == ("https://e.example.com/5", False)
    chat.note("https://b.example.com/2", ask=True)
    assert chat.page("https://b.example.com/2")[1] is False


def test_a_private_page_never_opens_as_part_of_a_longer_address():
    chat = Addresses()
    chat.note("https://intranet.example.com/a人事", ask=True)
    assert chat.page("https://intranet.example.com/a") == ("https://intranet.example.com/a", True)


def test_a_long_address_goes_without_what_only_counts_visitors():
    base = "https://mp.weixin.qq.com/s?__biz=MzI3MTIwNjc4NA==&mid=2247483712&idx=1&sn=0123456789abcdef0123456789abcdef"
    chat = Addresses()
    chat.given(f"{base}&chksm={'eac4f6b1' * 20}&scene=21#wechat_redirect")
    (known, _), = chat.pages.values()
    assert len(known) > 250 and chat.page(known) == (base, False)
    chat.given("https://example.com/" + "a" * 300)
    assert chat.page("https://example.com/" + "a" * 300) == ("", False)
