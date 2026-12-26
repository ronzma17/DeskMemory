"""The web addresses in a chat with the AI.

Which pages it may open. An address can carry something away ("https://example.com/?note=<something private>"),
and any text the AI reads can try to talk it into that. So it opens only an address that the user gave in this
chat or that a web search found, never one it has just put together. One from the browsing history or from an
answer before needs the user's yes: they see the address first.

How it sees them. Masking private numbers takes the random ids in many addresses for passwords, and what is left
leads nowhere. The AI gets such an address as "https://example.com/[link 3fa92c]", and the app puts the real one
back: to open the page, and in the answer.
"""
from __future__ import annotations

import hashlib
import re
from urllib.parse import quote, unquote, urlsplit

from server.memory_scope import MAX_ADDRESS, public_address

from .redact import redact_for_ai

# With or without https://, up to a space, a quotation mark or Chinese punctuation.
_END = r"""\s<>"`|\\“”‘’，。；：！？、（）【】《》「」『』…"""
_ADDRESS = re.compile(rf"(?i)(?:https?://[^/?#'{_END}]+|(?<![a-z0-9@_./:%-])(?:[a-z0-9-]+\.)+[a-z]{{2,}}(?::\d+)?"
                      rf"(?![a-z0-9@-]))(?:[/?#][^{_END}]*)?")
_LINK = re.compile(r"(?i)(?:(?:https?://)?[a-z0-9.-]+/)?\[link ([0-9a-f]{6})\]")
_OPENS = {")": "(", "]": "[", "}": "{"}
LONG = 60                  # characters of an address in a mail
_TRACKING = re.compile(r"(?i)(?<=[?&])(?:utm_\w+|fbclid|gclid|msclkid|spm|chksm|scene)=[^&#]*&?")


def _in(text: str):
    """The addresses in a text, without the punctuation of the sentence around them: "(see example.com/a)."."""
    for m in _ADDRESS.finditer(text):
        url = m[0]
        while url[-1] in ".,;:!?*'" or url[-1] in _OPENS and url.count(url[-1]) > url.count(_OPENS[url[-1]]):
            url = url[:-1]
        yield m.start(), url


def _same(url: str) -> str:
    """The same text for the same page, however its address is written."""
    host, slash, path = re.sub(r"(?i)^(?:https?://)?(?:www\.)?", "", unquote(url)).partition("#")[0].partition("/")
    return (host.casefold() + slash + path).rstrip("/")


def _to_open(url: str) -> str:
    """An address the way a server gets it, or "" if it can't be a public page."""
    url = url if re.match(r"(?i)https?://", url) else "https://" + url
    try:
        host = urlsplit(url).hostname or ""
        if not host.isascii():
            url = url.replace(host, host.encode("idna").decode(), 1)
    except (ValueError, UnicodeError):
        return ""
    url = quote(url.partition("#")[0], safe="!$%&'()*+,/:;=?@[]~")
    if len(url) > MAX_ADDRESS:
        url = _TRACKING.sub("", url).rstrip("?&")
    return public_address(url)


def hide(text: str, links: dict | None = None, longest: int = 0) -> str:
    """The text with "https://example.com/[link 3fa92c]" for each address that masking would break. An address
    gets the same name every time. links: gets {"3fa92c": the address}. longest: also for those with more characters."""
    out, end = [], 0
    for start, url in _in(text):
        url = re.match(r"[!-~]*", url)[0]                  # a random id has no Chinese characters in it
        scheme, _, rest = url.rpartition("://")
        host = re.match(r"[^/?#]*", rest)[0]
        if len(host) == len(rest) or redact_for_ai(url) == url and not (longest and len(url) > longest):
            continue
        key = hashlib.sha256(url.encode()).hexdigest()[:6]
        if links is not None:
            links[key] = url
        out += [text[end:start], scheme and scheme + "://", host.lower(), f"/[link {key}]"]
        end = start + len(url)
    return "".join(out) + text[end:]


class Addresses:
    def __init__(self) -> None:
        self.links: dict[str, str] = {}                    # what "[link 3fa92c]" stands for
        self.pages: dict[str, tuple[str, bool]] = {}       # _same(): (the address, only after the user's yes)

    def note(self, url: str, ask: bool = False) -> str:
        """A page that may be opened. Returns its address the way the AI gets it."""
        if same := _same(url):
            was, asks = self.pages.get(same, (url, True))
            self.pages[same] = was, ask and asks
        return hide(url, self.links)

    def given(self, text: str, ask: bool = False) -> str:
        """A text from the user. The pages in it may be opened. Returns it the way the AI gets it."""
        for _, url in _in(text):
            self.note(url, ask)
        return redact_for_ai(hide(text, self.links))

    def seen(self, text: str) -> str:
        """The same for a text from earlier: the pages in it need the user's yes."""
        return self.given(text, ask=True)

    def free(self, text: str) -> list[str]:
        """The addresses in a text that may be opened without asking the user."""
        return [url for _, url in _in(text) if (found := self.page(url)) and found[0] and not found[1]]

    def mail(self, text: str) -> str:
        """The same for a text from a mail or a page of the user. The addresses in there are often hundreds of characters
        long, so the AI gets only the beginning of those."""
        for _, url in _in(text):
            self.note(url, ask=True)
        return redact_for_ai(hide(text, self.links, LONG))

    def real(self, text: str) -> str:
        """What the AI wrote, with the real addresses."""
        return _LINK.sub(lambda m: self.links.get(m[1].lower(), m[0]), text)

    def page(self, asked: str) -> tuple[str, bool]:
        """(the address to open, whether the user has to agree first), or ("", False)"""
        same = _same(next((url for _, url in _in(self.real(asked))), ""))
        url, ask = self.pages.get(same, ("", False))
        if not url and same:
            # "看看https://example.com/a这篇文章": only the AI knows where the address ends.
            url, ask = next((row for page, row in self.pages.items()
                             if page.startswith(same) and not page[len(same)].isascii()), ("", False))
            url = next((url[:n] for n in range(len(url), 0, -1) if _same(url[:n]) == same), "")
        return _to_open(url) if url else "", ask


def of_chat(turns: list[dict]) -> Addresses:
    """The pages that came up in the exchanges before this one."""
    from .conversation import first_asked
    known = Addresses()
    for turn in turns:
        known.seen(str(turn.get("answer") or ""))
        for x in ({"q": first_asked(turn), "by": turn.get("by")}, *(turn.get("added") or [])):
            known.given(x["q"], ask=x.get("by") == "main")            # the AI of the main chat wrote that (team.py)
        for text in (turn.get("file"), *(turn.get("links") or [])):
            known.given(str(text or ""))
        for url in turn.get("pages") or []:                # ... and could open these without asking
            known.note(url)
        for entry in turn.get("web") or []:
            for site in entry.get("sites") or []:
                known.note(site["url"])
    return known
