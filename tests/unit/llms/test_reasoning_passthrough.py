"""DeepSeek's thinking mode asks its ``reasoning_content`` back; only the wire
can say it — langchain-openai forwards neither the field nor a thinking block."""

import asyncio
import json

import httpx
import pytest

from src.llms.reasoning_passthrough import (
    arequest_hook,
    hooks_for,
    needs_passthrough,
    pad_reasoning_content,
    request_hook,
)


def _payload(model: str = "deepseek-flash") -> dict:
    return {
        "model": model,
        "messages": [
            {"role": "user", "content": "查天气"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "晴"},
        ],
    }


def test_only_a_deepseek_named_model_needs_the_field():
    assert needs_passthrough("deepseek-flash") is True
    assert needs_passthrough("deepseek-v4-pro") is True
    assert needs_passthrough("mimo-v2.6-flash") is False
    assert needs_passthrough(None) is False


def test_the_pad_adds_the_field_to_assistant_messages_only():
    payload = _payload()
    assert pad_reasoning_content(payload) is True
    assert payload["messages"][1]["reasoning_content"] == ""
    assert "reasoning_content" not in payload["messages"][0]
    assert "reasoning_content" not in payload["messages"][2]


def test_the_pad_is_a_noop_for_another_model_or_when_already_present():
    other = _payload("mimo-v2.6-flash")
    assert pad_reasoning_content(other) is False
    assert "reasoning_content" not in other["messages"][1]

    done = _payload()
    done["messages"][1]["reasoning_content"] = "already here"
    assert pad_reasoning_content(done) is False
    assert done["messages"][1]["reasoning_content"] == "already here"


def test_hooks_are_built_only_for_a_deepseek_model():
    sync, async_ = hooks_for("deepseek-flash")
    assert sync == [request_hook] and async_ == [arequest_hook]
    assert hooks_for("mimo-v2.6-flash") == ([], [])


def _request(payload: dict) -> httpx.Request:
    return httpx.Request(
        "POST",
        "https://gateway.example/v1/chat/completions",
        content=json.dumps(payload).encode(),
        headers={"content-type": "application/json"},
    )


def test_the_hook_pads_the_body_and_keeps_content_length():
    request = _request(_payload())
    request_hook(request)
    body = json.loads(request.content)
    assert body["messages"][1]["reasoning_content"] == ""
    assert int(request.headers["content-length"]) == len(request.content)


def test_the_hook_leaves_a_body_it_cannot_use_alone():
    # Another model on the same gateway.
    request = _request(_payload("mimo-v2.6-flash"))
    before = request.content
    request_hook(request)
    assert request.content == before

    # Not a chat completion, and not JSON.
    other = httpx.Request("POST", "https://gateway.example/v1/embeddings", content=b"\x00\x01")
    request_hook(other)
    assert other.content == b"\x00\x01"

    compressed = httpx.Request(
        "POST",
        "https://gateway.example/v1/chat/completions",
        content=json.dumps(_payload()).encode(),
        headers={"content-encoding": "gzip"},
    )
    request_hook(compressed)
    assert b"reasoning_content" not in compressed.content


def test_the_async_hook_does_the_same():
    request = _request(_payload())
    asyncio.run(arequest_hook(request))
    assert json.loads(request.content)["messages"][1]["reasoning_content"] == ""


def test_the_hook_streams_from_the_requests_own_httpx_fork():
    """The openai SDK runs on httpx2: a stream built from httpx fails its
    sync/async check and the call dies before it is sent."""
    httpx2 = pytest.importorskip("httpx2")
    request = httpx2.Request(
        "POST",
        "https://gateway.example/v1/chat/completions",
        content=json.dumps(_payload()).encode(),
        headers={"content-type": "application/json"},
    )
    request_hook(request)
    assert json.loads(request.content)["messages"][1]["reasoning_content"] == ""
    assert isinstance(request.stream, httpx2.ByteStream)


def test_the_client_built_for_a_deepseek_model_carries_the_hook():
    """The hook is attached where the client is built, so every call the model
    makes — the fallback's first one included — already carries the field."""
    from src.llms.llm import LLM
    from src.llms.model_spec import ModelSpec

    def build(model_id: str):
        spec = ModelSpec(name=model_id, model_id=model_id, provider="openai")
        return LLM(spec, api_key="k").get_llm()

    deepseek = build("deepseek-flash")
    assert request_hook in deepseek.http_client.event_hooks["request"]
    assert arequest_hook in deepseek.http_async_client.event_hooks["request"]

    other = build("mimo-v2.6-flash")
    assert request_hook not in (other.http_client.event_hooks["request"] if other.http_client else [])


@pytest.mark.parametrize("path", ["/v1/chat/completions", "/chat/completions/"])
def test_the_hook_recognises_the_path_with_or_without_a_prefix(path):
    request = httpx.Request(
        "POST", f"https://gateway.example{path}", content=json.dumps(_payload()).encode()
    )
    request_hook(request)
    assert json.loads(request.content)["messages"][1]["reasoning_content"] == ""
