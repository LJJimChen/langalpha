"""Give DeepSeek's thinking mode the ``reasoning_content`` it asks back.

DeepSeek's thinking API refuses a request whose assistant turns carry no
``reasoning_content`` — "The ``reasoning_content`` in the thinking mode must
be passed back to the API" — once the request no longer ends on a user turn,
which is the shape every tool result leaves. That field cannot be repaired on
the message side: langchain-openai neither extracts it from a reply nor sends
it (``_convert_message_to_dict`` forwards only name, tool_calls, function_call
and audio), and it drops ``thinking`` content blocks on the way out, so both
levers ``reasoning_payload`` has for other clients are invisible here.

The wire is the only place left. An httpx request hook reads the JSON body
and adds an empty field to each assistant message missing it, which the API
accepts with thinking on or off. The hook is attached only to clients whose
model id names DeepSeek, and re-checks the body's own model before touching
it, so nothing else on the wire changes.
"""

from __future__ import annotations

import importlib
import json
from typing import Any

import httpx

# The model ids this rule is for: the manifest's and anything a gateway
# serves under a name of its own. Checked again against the body, which is
# what the API routes on.
_MODEL_MARKER = "deepseek"


def _byte_stream(request: httpx.Request, body: bytes) -> Any:
    """A ``ByteStream`` of the same httpx the request belongs to.

    The openai SDK runs on its own vendored fork (``httpx2``) beside the
    ``httpx`` this module imports: a stream of the wrong package fails the
    sync/async check in the other one's ``_send_single_request`` and the call
    dies before it is sent. The package the request came from is the one its
    stream has to come from too.
    """
    package = type(request).__module__.split(".", 1)[0]
    stream_cls = getattr(importlib.import_module(package), "ByteStream", None)
    if stream_cls is None:
        raise AttributeError(f"no ByteStream in {package!r}")
    return stream_cls(body)


def needs_passthrough(model: str | None) -> bool:
    """Whether a client serving ``model`` must carry the field back."""
    return bool(model) and _MODEL_MARKER in model.lower()


def pad_reasoning_content(payload: dict[str, Any]) -> bool:
    """Add ``reasoning_content`` to the assistant messages of ``payload`` that
    lack it, in place. Returns whether anything was added.

    Empty satisfies the check, so a turn another model wrote is padded rather
    than invented: the API only requires the field to be present.
    """
    if not needs_passthrough(str(payload.get("model") or "")):
        return False
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return False
    changed = False
    for message in messages:
        if isinstance(message, dict) and message.get("role") == "assistant":
            if "reasoning_content" not in message:
                message["reasoning_content"] = ""
                changed = True
    return changed


def _rewrite(request: httpx.Request) -> None:
    """Pad the chat-completions body ``request`` carries, if it needs it."""
    if not request.url.path.rstrip("/").endswith("/chat/completions"):
        return
    if request.headers.get("content-encoding"):
        return  # not ours to decode; a compressed body is left as sent
    try:
        raw = request.content
    except Exception:  # a streamed body we cannot read: leave it alone
        return
    if not raw:
        return
    try:
        payload = json.loads(raw)
    except ValueError:
        return
    if not isinstance(payload, dict) or not pad_reasoning_content(payload):
        return
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    # httpx 0.28 exposes no setter for the body: the stream is what the
    # transport sends, ``_content`` what later readers see, and the length
    # header has to follow both. Any of it failing leaves the request as it
    # was rather than lose the call over the repair.
    try:
        request.stream = _byte_stream(request, body)
        request._content = body  # noqa: SLF001 - the pair above is the only way in
        request.headers["content-length"] = str(len(body))
        if "transfer-encoding" in request.headers:
            del request.headers["transfer-encoding"]
    except Exception:
        return


def request_hook(request: httpx.Request) -> None:
    """Sync event hook for ``httpx.Client``."""
    _rewrite(request)


async def arequest_hook(request: httpx.Request) -> None:
    """Async event hook for ``httpx.AsyncClient``."""
    _rewrite(request)


def hooks_for(model: str | None) -> tuple[list[Any], list[Any]]:
    """``(sync, async)`` request hooks for a client serving ``model``, empty
    when the model needs no passthrough."""
    if not needs_passthrough(model):
        return [], []
    return [request_hook], [arequest_hook]
