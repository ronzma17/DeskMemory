"""A temporary phone question. No chat writes, model overrides, attachments or clipboard.

The bridge authenticates the device and grants the separate Ask permission.
This module also checks the desktop's actual AI opt-in and account entitlement.
Only the desktop's existing redacting Asker sends excerpts to its provider.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable

import sqlcipher3

from . import ask as ai, privacy
from .phone_records import PhoneRecords, _settings


class _Stop(Exception):
    """A fixed code suitable for the phone, never a provider exception."""


def _config(folder: Path) -> tuple[str, str, str]:
    # load_settings() may create a file, back it up, or migrate an old version.
    try:
        data = json.loads(privacy.settings_path(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise _Stop("ai_disabled") from None
    if (not isinstance(data, dict) or data.get("version") != privacy.SETTINGS_VERSION
            or data.get("ai_opt_in") is not True or data.get("ai_enabled") is not True):
        raise _Stop("ai_disabled")
    provider = data.get("ai_provider")
    url = data.get("ai_relay_url", "")
    model = data.get("ai_model", "")
    if isinstance(model, str):
        if provider == "gemini" and model:
            return provider, "", model
        if provider == "relay" and isinstance(url, str) and url.startswith("https://"):
            return provider, url, model
    raise _Stop("ai_disabled")


def _check_plan(info: dict) -> None:
    # Read /me each time. UI previews never grant access. Independently purchased
    # credits can still pay for a question before the welcome gift is claimed.
    if (info.get("plan") == "free" and (info.get("welcome") or {}).get("pending")
            and (info.get("why") != "credits" or (info.get("credits") or 0) <= 0)):
        raise _Stop("gift_pending")
    if not info.get("ai", bool(info.get("models"))) or not info.get("models"):
        raise _Stop("credits")
    if (info.get("points_limit") is not None
            and info.get("points_used", 0) >= info["points_limit"]
            and (info.get("credits") or 0) <= 0):
        raise _Stop("credits")


class _Guarded:
    """Check each HTTP attempt, including provider retries and model fallbacks."""

    def __init__(self, check, *args):
        super().__init__(*args, timeout=25)
        self.check = check
        self.deadline = time.monotonic() + ai.MAX_SECONDS

    def _post(self, url, body=None):
        self.check("send")
        if time.monotonic() > self.deadline:
            raise _Stop("busy")
        return super()._post(url, body)


class _Relay(_Guarded, ai.RelayProvider):
    pass


class _Gemini(_Guarded, ai.GeminiProvider):
    pass


class _PhoneAsker(ai.Asker):
    """Each tool gets a fresh short-lived reader. Wait for AI with no database open."""

    def __init__(self, records, provider, auto):
        super().__init__(None, provider, auto=auto)
        self.records = records
        # Notes are outside the phone's scope. Desktop note reads can also
        # migrate legacy favorites, which a phone question must never do.
        self.tools = [tool for tool in self.tools if tool["name"] != "search_notes"]
        self.remaining = 24

    def _run_tool(self, name, args):
        if self.remaining <= 0:
            raise _Stop("busy")
        self.remaining -= 1
        query = str(args.get("query", "")).strip()[:100]
        if name == "search_web":
            items = self.records.list("web", q=query)["items"][:10] if query else []
            return {"results": [{"title": x["title"], "url": x["text"], "ts": x["ts"]}
                                for x in items]}
        if name == "search_files":
            # Desktop find_files probes the live filesystem and uploads.search
            # can run schema migrations. Only use already indexed metadata here.
            items = self.records.list("file", q=query)["items"][:5] if query else []
            return {"results": [{"name": x["title"], "event": x["app"], "ts": x["ts"]}
                                for x in items]}
        if name not in ("read_screen", "search_screen"):
            return {"error": "unsupported tool"}
        with self.records.reader() as store:
            self.store = store
            try:
                result = super()._run_tool(name, args)
            finally:
                self.store = None
        # A user can change exclusions after a screenshot was recorded.
        settings = _settings(self.records.data_dir)

        def visible(hit):
            return not privacy.skip_reason(hit.get("program"), hit.get("window"), settings)

        if name == "read_screen":
            return result if visible(result) else {"error": "screen unavailable"}
        return {"results": [hit for hit in result["results"] if visible(hit)]}


def _sources(records, ids):
    if not ids:
        return []
    settings = _settings(records.data_dir)
    sources = []
    with records.reader() as store:
        for cid in ids[:24]:
            if not 0 < cid < 2**63:
                continue
            row = store.conn.execute(
                "SELECT ts, app, window_title, image_path FROM captures WHERE id=?", (cid,)
            ).fetchone()
            if row and not privacy.skip_reason(row[1], row[2], settings):
                sources.append(dict(id=str(cid), kind="screen", ts=row[0], app=row[1] or "",
                                    title=row[2] or row[1] or "", text="", image=bool(row[3])))
    return sources


def ask(data_dir: Path, question: str, *, active: Callable[[], bool] = lambda: True) -> dict:
    """Single turn. The optional session guard can revoke access between model rounds."""
    if not isinstance(question, str) or not question.strip() or len(question) > 2000:
        return {"error": "bad_question"}
    try:
        if not active():
            raise _Stop("ai_disabled")
        config = _config(data_dir)
        kind, url, model = config
        relay = kind == "relay"
        key_file = ai.RELAY_TOKEN_FILE if relay else ai.AI_KEY_FILE
        key = ai.load_ai_key(data_dir, key_file)
        if not key:
            raise _Stop("signin" if relay else "ai_disabled")
        settings = _settings(data_dir)

        def check(stage):
            if not active() or _config(data_dir) != config or _settings(data_dir) != settings:
                raise _Stop("ai_disabled")
            if stage in ("send", "finish") and ai.load_ai_key(data_dir, key_file) != key:
                raise _Stop("signin" if relay else "ai_disabled")

        records = PhoneRecords(data_dir)
        auto = None
        if relay:
            with records.reader() as store:
                if store.get_meta("dev:preview") == "gift":
                    raise _Stop("gift_pending")
            provider = _Relay(check, url, key, model)
            info = provider.me()
            _check_plan(info)
            if model not in info["models"]:
                provider.model = ""  # current relay selects a model allowed on this plan
        else:
            provider = _Gemini(check, key, model)
            if model == "auto":
                auto = {"simple": "gemini-3.5-flash-lite", "hard": "gemini-3.8-flash"}

        asker = _PhoneAsker(records, provider, auto)
        asker.on_stage = check
        answer = asker.ask(question.strip())
        check("finish")
        result = {"answer": answer.text, "sources": _sources(records, answer.sources),
                  "model": answer.model}
        if hasattr(provider, "spent"):
            result["points"] = provider.spent
        return result
    except _Stop as exc:
        return {"error": exc.args[0]}
    except ai.ProviderError as exc:
        if getattr(exc, "quota", None) or exc.code == 402:
            return {"error": "credits"}
        if exc.code == 401:
            return {"error": "signin"}
        return {"error": "busy" if exc.code in ai.RETRY_CODES else "ai_unavailable"}
    except (sqlcipher3.OperationalError, TimeoutError):
        return {"error": "busy"}
    except Exception:
        # No diagnostics or exception text from a credential store, provider or tool.
        return {"error": "ai_unavailable"}
