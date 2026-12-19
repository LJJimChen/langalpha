"""Multi-key Tavily rotation, cooldowns, and key-safe error handling."""

import asyncio
import logging

import httpx
import pytest

from src.tools.web.providers._tavily_keys import (
    TavilyKeyPool,
    classify_tavily_failure,
    cooldown_seconds,
    get_tavily_key_pool,
    parse_tavily_keys,
    split_tavily_keys,
)
from src.tools.web.types import FetchRequest, WebErrorType, WebToolError


class InvalidAPIKeyError(Exception):
    pass


class UsageLimitExceededError(Exception):
    pass


class ForbiddenError(Exception):
    pass


class BadRequestError(Exception):
    pass


def _status_error(status: int, body: str = "scripted") -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://api.tavily.com/search")
    response = httpx.Response(status, request=request, text=body)
    return httpx.HTTPStatusError(
        f"Tavily API error {status}: {body}", request=request, response=response
    )


class TestKeyParsing:
    def test_split_handles_commas_whitespace_quotes_and_dedupes(self):
        assert split_tavily_keys(" a, b\n c\tb , 'd' ") == ["a", "b", "c", "d"]
        assert split_tavily_keys("") == []
        assert split_tavily_keys(None) == []

    def test_parse_merges_alias_and_primary_key(self):
        env = {
            "TAVILY_API_KEYS": "alias-1, alias-2",
            "TAVILY_API_KEY": "primary-1\nalias-2,primary-2",
        }
        assert parse_tavily_keys(env) == [
            "alias-1",
            "alias-2",
            "primary-1",
            "primary-2",
        ]
        assert parse_tavily_keys({"TAVILY_API_KEY": "one,two"}) == ["one", "two"]
        assert parse_tavily_keys({}) == []

    def test_fingerprint_hides_the_full_key(self):
        secret = "tvly-super-secret-value-1234"
        pool = TavilyKeyPool([secret], cache=None)
        key = pool.keys[0]
        assert secret not in repr(key)
        assert key.fingerprint == "tvly-...1234"
        assert secret not in key.fingerprint


class TestFailureClassification:
    @pytest.mark.parametrize(
        ("status", "body", "category", "rotate", "cooldown_kind"),
        [
            (401, "bad key", "auth", True, "auth"),
            (402, "no credit", "quota", True, "quota"),
            (403, "forbidden", "auth", True, "auth"),
            (429, "slow down", "rate_limit", True, "rate_limit"),
            (
                429,
                "This request exceeds your plan's set usage limit",
                "quota",
                True,
                "quota",
            ),
            (432, "plan usage limit", "quota", True, "quota"),
            (433, "quota exceeded", "quota", True, "quota"),
            (400, "bad query", "request", False, "request"),
            (408, "timeout", "transient", True, "transient"),
            (500, "server error", "transient", True, "transient"),
        ],
    )
    def test_http_status_mapping(self, status, body, category, rotate, cooldown_kind):
        decision = classify_tavily_failure(_status_error(status, body))
        assert decision.category == category
        assert decision.rotate is rotate
        assert decision.category == cooldown_kind

    def test_sdk_error_classes(self):
        assert classify_tavily_failure(InvalidAPIKeyError("bad")).category == "auth"
        usage = classify_tavily_failure(UsageLimitExceededError("Rate limit exceeded"))
        assert (usage.category, usage.web_error_type) == (
            "rate_limit",
            WebErrorType.RATE_LIMITED,
        )
        quota = classify_tavily_failure(
            ForbiddenError("This request exceeds your plan's set usage limit")
        )
        assert (quota.category, quota.web_error_type) == (
            "quota",
            WebErrorType.BUDGET_EXCEEDED,
        )
        forbidden = classify_tavily_failure(ForbiddenError("forbidden"))
        assert forbidden.category == "auth"
        assert classify_tavily_failure(BadRequestError("bad")).rotate is False
        assert classify_tavily_failure(TimeoutError("slow")).category == "transient"

    def test_cooldown_defaults_and_env_overrides(self, monkeypatch):
        monkeypatch.delenv("TAVILY_KEY_COOLDOWN_SECONDS", raising=False)
        monkeypatch.delenv("TAVILY_KEY_RATE_LIMIT_COOLDOWN_SECONDS", raising=False)
        assert cooldown_seconds("quota") == 900.0
        assert cooldown_seconds("auth") == 900.0
        assert cooldown_seconds("rate_limit") == 60.0
        monkeypatch.setenv("TAVILY_KEY_COOLDOWN_SECONDS", "120")
        monkeypatch.setenv("TAVILY_KEY_RATE_LIMIT_COOLDOWN_SECONDS", "15")
        assert cooldown_seconds("quota") == 120.0
        assert cooldown_seconds("rate_limit") == 15.0


@pytest.mark.asyncio
class TestKeyPoolExecution:
    async def test_round_robin_spreads_requests(self):
        pool = TavilyKeyPool(["key-aaaaaaaaaaaa", "key-bbbbbbbbbbbb", "key-cccccccccccc"], cache=None)
        seen = []

        async def op(key):
            seen.append(key.index)
            return key.index

        for _ in range(6):
            await pool.execute(op)
        assert seen == [0, 1, 2, 0, 1, 2]

    async def test_same_key_never_runs_concurrently(self):
        pool = TavilyKeyPool(["key-only-aaaaaaaa"], cache=None, wait_timeout=2)
        active = 0
        max_active = 0

        async def op(key):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.02)
            active -= 1
            return key.index

        results = await asyncio.gather(*(pool.execute(op) for _ in range(4)))
        assert results == [0, 0, 0, 0]
        assert max_active == 1

    async def test_quota_failure_cools_key_and_rotates(self):
        pool = TavilyKeyPool(["key-aaaaaaaaaaaa", "key-bbbbbbbbbbbb", "key-cccccccccccc"], cache=None)
        calls = []

        async def op(key):
            calls.append(key.index)
            if key.index == 0:
                raise ForbiddenError(
                    "This request exceeds your plan's set usage limit. "
                    "Upgrade your plan."
                )
            return key.index

        assert await pool.execute(op) == 1
        for _ in range(5):
            assert await pool.execute(op) in (1, 2)
        assert calls.count(0) == 1
        assert 1 in calls and 2 in calls

    async def test_all_keys_fail_gives_explicit_error_and_redacts_keys(self, caplog):
        secret_a = "tvly-secret-aaaaaaaa-1111"
        secret_b = "tvly-secret-bbbbbbbb-2222"
        pool = TavilyKeyPool([secret_a, secret_b], cache=None)

        async def op(key):
            raise InvalidAPIKeyError(f"invalid key: {key.value}")

        with caplog.at_level(
            logging.WARNING, logger="src.tools.web.providers._tavily_keys"
        ):
            with pytest.raises(WebToolError) as excinfo:
                await pool.execute(op)

        message = str(excinfo.value)
        assert "All 2 Tavily keys unavailable" in message
        assert secret_a not in message and secret_b not in message
        assert "tvly-...2222" in message
        assert excinfo.value.error.type == WebErrorType.FORBIDDEN
        assert secret_a not in caplog.text and secret_b not in caplog.text
        assert "tvly-...1111" in caplog.text and "tvly-...2222" in caplog.text

    async def test_all_cooling_reports_unavailable_without_attempting(self):
        pool = TavilyKeyPool(["key-aaaaaaaaaaaa", "key-bbbbbbbbbbbb"], cache=None)

        async def always_quota(key):
            raise _status_error(432, "exceeds your plan's set usage limit")

        with pytest.raises(WebToolError, match="All 2 Tavily keys unavailable"):
            await pool.execute(always_quota)

        calls = 0

        async def should_not_run(key):
            nonlocal calls
            calls += 1
            return "ok"

        with pytest.raises(WebToolError) as excinfo:
            await pool.execute(should_not_run)
        assert calls == 0
        assert "cooling down" in str(excinfo.value)
        assert excinfo.value.error.type == WebErrorType.BUDGET_EXCEEDED

    async def test_bad_request_does_not_rotate(self):
        pool = TavilyKeyPool(["key-aaaaaaaaaaaa", "key-bbbbbbbbbbbb"], cache=None)
        calls = []

        async def op(key):
            calls.append(key.index)
            raise _status_error(400, "bad query")

        with pytest.raises(httpx.HTTPStatusError):
            await pool.execute(op)
        assert calls == [0]

    async def test_transient_error_retries_only_one_other_key(self):
        pool = TavilyKeyPool(["key-aaaaaaaaaaaa", "key-bbbbbbbbbbbb", "key-cccccccccccc"], cache=None)
        calls = []

        async def op(key):
            calls.append(key.index)
            raise httpx.ConnectTimeout("slow")

        with pytest.raises(httpx.ConnectTimeout):
            await pool.execute(op)
        assert calls == [0, 1]

    async def test_shared_pool_reuses_state_for_same_keys(self):
        keys = ("pool-key-aaaaaaaa-1111", "pool-key-bbbbbbbb-2222")
        pool_a = get_tavily_key_pool(",".join(keys))
        pool_b = get_tavily_key_pool(",".join(keys))
        assert pool_a is not None and pool_a is pool_b

    async def test_fetch_adapter_rotates_to_next_key(self, monkeypatch):
        from src.tools.web.providers import tavily

        secret_a = "tvly-secret-aaaaaaaa-1111"
        secret_b = "tvly-secret-bbbbbbbb-2222"
        pool = TavilyKeyPool([secret_a, secret_b], cache=None)
        monkeypatch.setattr(tavily, "get_tavily_key_pool", lambda api_key=None: pool)
        auth_headers = []

        async def fake_request_json(method, url, **kwargs):
            auth = kwargs["headers"]["Authorization"]
            auth_headers.append(auth)
            if secret_a in auth:
                raise _status_error(432, "exceeds your plan's set usage limit")
            return {
                "results": [
                    {"url": "https://site.example/page", "raw_content": "# Page body"}
                ]
            }

        monkeypatch.setattr(tavily, "request_json", fake_request_json)
        resp = await tavily.TavilyFetchAdapter().fetch(
            FetchRequest(urls=["https://site.example/page"]), {}
        )
        assert resp.results[0].ok
        assert resp.results[0].markdown == "# Page body"
        assert auth_headers == [
            f"Bearer {secret_a}",
            f"Bearer {secret_b}",
        ]

    async def test_search_adapter_rotates_keys(self, monkeypatch):
        from src.tools.web.providers import tavily
        from src.tools.web.types import SearchRequest

        secret_a = "tvly-secret-aaaaaaaa-1111"
        secret_b = "tvly-secret-bbbbbbbb-2222"
        pool = TavilyKeyPool([secret_a, secret_b], cache=None)
        monkeypatch.setattr(tavily, "get_tavily_key_pool", lambda api_key=None: pool)
        auth_headers = []

        async def fake_search_json(method, url, **kwargs):
            auth = kwargs["headers"]["Authorization"]
            auth_headers.append(auth)
            if secret_a in auth:
                raise _status_error(432, "exceeds your plan's set usage limit")
            return {"query": "hello", "results": []}

        monkeypatch.setattr(tavily, "search_json", fake_search_json)
        resp = await tavily.TavilySearchAdapter().search(SearchRequest(query="hello"), {})
        assert resp.provider == "tavily"
        assert resp.results == ()
        assert auth_headers == [
            f"Bearer {secret_a}",
            f"Bearer {secret_b}",
        ]
