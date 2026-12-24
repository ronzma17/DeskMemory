"""Claude's answers the way they really arrive: as a stream of events."""
import io
import json
import queue
import types


def events(message):
    """The events of a whole message, in the order Claude's documentation gives."""
    usage = dict(message.get("usage") or {})
    counted = {k: usage.pop(k) for k in ("output_tokens", "server_tool_use") if k in usage}
    yield {"type": "message_start", "message": {"id": "m", "content": [], "usage": {**usage, "output_tokens": 1}}}
    yield {"type": "ping"}
    for i, block in enumerate(message["content"]):
        first, deltas = dict(block), []
        if block["type"] == "text":
            first = {"type": "text", "text": ""}
            deltas += [{"type": "citations_delta", "citation": c} for c in block.get("citations") or []]
            deltas += [{"type": "text_delta", "text": block["text"][j:j + 9]} for j in range(0, len(block["text"]), 9)]
        elif block["type"] == "tool_use":
            first, args = dict(block, input={}), json.dumps(block["input"], ensure_ascii=False)
            deltas = [{"type": "input_json_delta", "partial_json": args[j:j + 5]} for j in range(0, len(args), 5)]
        elif block["type"] == "thinking":
            first = dict(block, thinking="", signature="")
            deltas = [{"type": "thinking_delta", "thinking": block["thinking"], "estimated_tokens": 40},
                      {"type": "signature_delta", "signature": block["signature"]}]
        yield {"type": "content_block_start", "index": i, "content_block": first}
        yield from ({"type": "content_block_delta", "index": i, "delta": d} for d in deltas)
        yield {"type": "content_block_stop", "index": i}
    yield {"type": "message_delta", "delta": {"stop_reason": message.get("stop_reason", "end_turn"), "stop_sequence": None},
           "usage": counted}
    yield {"type": "message_stop"}


def lines(*sent):
    """Gemini's events have no type."""
    return b"".join(((f"event: {e['type']}\n" if "type" in e else "") + f"data: {json.dumps(e)}\n\n").encode() for e in sent)


def streamed(message):
    return lines(*events(message))


class Connection:
    """An answer that is still being written: give() it events, and it waits for more until it ends or is hung up."""

    def __init__(self, *sent):
        self.status, self.hung_up, self.rest, self.buffer = 200, False, queue.Queue(), io.BytesIO()
        self.fp = types.SimpleNamespace(raw=types.SimpleNamespace(_sock=self))
        self.give(*sent)

    def give(self, *sent):
        for event in sent:
            self.rest.put(lines(event))

    def shutdown(self, how):
        self.hung_up = True
        self.rest.put(b"")

    def readline(self, limit=-1):
        while not (line := self.buffer.readline(limit)):
            if self.hung_up or not (more := self.rest.get(timeout=20)):
                return b""
            self.buffer = io.BytesIO(more)
        return line

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.fp = None                         # closed, so there is nothing to hang up any more
