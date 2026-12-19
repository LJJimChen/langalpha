"""Multi-key rotation and cooldown for Tavily call sites.

Keys are read from ``TAVILY_API_KEYS`` and/or ``TAVILY_API_KEY`` as a
comma/whitespace-separated list. Requests are spread round-robin and each key
is used by at most one call at a time (an in-process lock plus a short Redis
lease across workers). Key-scoped failures cool that key down and move to the
next one; user errors fail immediately instead of burning the other keys.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import os
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, Optional, TypeVar

import httpx

from src.tools.web.types import WebError, WebErrorType, WebToolError

logger = logging.getLogger(__name__)

T = TypeVar("T")

_SPLIT_RE = re.compile(r"[\s,]+")
_CURSOR_KEY = "tavily:key:cursor"
_LEASE_MS = 120_000
_DEFAULT_WAIT_SECONDS = 60.0
_CLIP = 300
_DEFAULT_CACHE = object()

_AUTH = "auth"
_QUOTA = "quota"
_RATE_LIMIT = "rate_limit"
_TRANSIENT = "transient"
_REQUEST = "request"

_QUOTA_MARKERS = (
    "quota",
    "usage limit",
    "usage_limit",
    "plan's set usage",
    "plan usage",
    "plan limit",
    "plan_limit",
    "exceeded your plan",
    "exceeds your plan",
    "exhausted",
    "insufficient credit",
    "out of credits",
    "credit balance",
    "billing",
)
_RATE_MARKERS = (
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "too_many_requests",
    "rate exceeded",
    "requests per second",
    "requests per minute",
)
_AUTH_MARKERS = (
    "invalid api key",
    "invalid_api_key",
    "invalid key",
    "unauthorized",
    "authentication failed",
    "api key is invalid",
)


@dataclass(frozen=True, repr=False)
class TavilyKey:
    """One key plus non-secret identifiers used for logs and Redis state."""

    value: str
    index: int
    fingerprint: str
    digest: str

    def __repr__(self) -> str:
        return f"TavilyKey(index={self.index}, fingerprint={self.fingerprint!r})"


@dataclass(frozen=True)
class FailureDecision:
    category: str
    rotate: bool
    web_error_type: WebErrorType
    http_status: Optional[int] = None


@dataclass(frozen=True)
class FailureAttempt:
    key: TavilyKey
    decision: FailureDecision
    error: BaseException


def split_tavily_keys(raw: Optional[str]) -> list[str]:
    """Split one env string into deduplicated keys, preserving order."""
    if not raw:
        return []
    keys: list[str] = []
    seen: set[str] = set()
    for part in _SPLIT_RE.split(raw):
        key = part.strip().strip("\"'")
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


def parse_tavily_keys(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """Merge ``TAVILY_API_KEYS`` and ``TAVILY_API_KEY`` into one key list."""
    source = os.environ if env is None else env
    keys: list[str] = []
    seen: set[str] = set()
    for name in ("TAVILY_API_KEYS", "TAVILY_API_KEY"):
        for key in split_tavily_keys(source.get(name)):
            if key not in seen:
                seen.add(key)
                keys.append(key)
    return keys


def _fingerprint(value: str, digest: str) -> str:
    if len(value) >= 12:
        prefix = "tvly" if value.startswith("tvly-") else "key"
        return f"{prefix}-...{value[-4:]}"
    return digest[:8]


def _make_key(value: str, index: int) -> TavilyKey:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
    return TavilyKey(
        value=value,
        index=index,
        fingerprint=_fingerprint(value, digest),
        digest=digest,
    )


def _looks_like(text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in text for marker in markers)


def _status_decision(status: int, body: str) -> FailureDecision:
    text = (body or "")[:2000].lower()
    if status == 401:
        return FailureDecision(_AUTH, True, WebErrorType.FORBIDDEN, status)
    if status == 402:
        return FailureDecision(_QUOTA, True, WebErrorType.BUDGET_EXCEEDED, status)
    if status in (432, 433):
        return FailureDecision(_QUOTA, True, WebErrorType.BUDGET_EXCEEDED, status)
    if status == 403:
        if _looks_like(text, _QUOTA_MARKERS):
            return FailureDecision(_QUOTA, True, WebErrorType.BUDGET_EXCEEDED, status)
        return FailureDecision(_AUTH, True, WebErrorType.FORBIDDEN, status)
    if status == 429:
        if _looks_like(text, _QUOTA_MARKERS):
            return FailureDecision(_QUOTA, True, WebErrorType.BUDGET_EXCEEDED, status)
        return FailureDecision(_RATE_LIMIT, True, WebErrorType.RATE_LIMITED, status)
    if status == 408:
        return FailureDecision(_TRANSIENT, True, WebErrorType.TIMEOUT, status)
    if status >= 500:
        return FailureDecision(_TRANSIENT, True, WebErrorType.PROVIDER_ERROR, status)
    if 400 <= status < 500:
        return FailureDecision(_REQUEST, False, WebErrorType.PROVIDER_ERROR, status)
    return FailureDecision(_TRANSIENT, True, WebErrorType.PROVIDER_ERROR, status)


def classify_tavily_failure(exc: BaseException) -> FailureDecision:
    """Tell key-scoped failures from request errors and transient outages."""
    if isinstance(exc, httpx.HTTPStatusError):
        response = exc.response
        status = response.status_code if response is not None else None
        if status is not None:
            body = ""
            if response is not None:
                try:
                    body = response.text or ""
                except Exception:
                    body = ""
            return _status_decision(status, body)

    name = type(exc).__name__
    message = str(exc) or ""
    lower = message.lower()

    if name == "InvalidAPIKeyError":
        return FailureDecision(_AUTH, True, WebErrorType.FORBIDDEN)
    if name == "UsageLimitExceededError":
        # The SDK maps HTTP 429 here. If the detail names quota, treat it as
        # exhausted; otherwise it is a short rate-limit cooldown.
        if _looks_like(lower, _QUOTA_MARKERS):
            return FailureDecision(_QUOTA, True, WebErrorType.BUDGET_EXCEEDED, 429)
        return FailureDecision(_RATE_LIMIT, True, WebErrorType.RATE_LIMITED, 429)
    if name == "ForbiddenError":
        # The SDK maps 403/432/433 here; 432/433 carry the plan-limit text.
        if _looks_like(lower, _QUOTA_MARKERS):
            return FailureDecision(_QUOTA, True, WebErrorType.BUDGET_EXCEEDED)
        return FailureDecision(_AUTH, True, WebErrorType.FORBIDDEN)
    if name in ("BadRequestError", "MissingAPIKeyError"):
        return FailureDecision(_REQUEST, False, WebErrorType.PROVIDER_ERROR, 400)
    if name == "TimeoutError" or isinstance(exc, (httpx.TimeoutException, asyncio.TimeoutError)):
        return FailureDecision(_TRANSIENT, True, WebErrorType.TIMEOUT)
    if isinstance(exc, httpx.HTTPError):
        return FailureDecision(_TRANSIENT, True, WebErrorType.PROVIDER_ERROR)
    if _looks_like(lower, _QUOTA_MARKERS):
        return FailureDecision(_QUOTA, True, WebErrorType.BUDGET_EXCEEDED)
    if _looks_like(lower, _RATE_MARKERS):
        return FailureDecision(_RATE_LIMIT, True, WebErrorType.RATE_LIMITED)
    if _looks_like(lower, _AUTH_MARKERS):
        return FailureDecision(_AUTH, True, WebErrorType.FORBIDDEN)
    return FailureDecision(_REQUEST, False, WebErrorType.PROVIDER_ERROR)


def _env_seconds(name: str, default: float) -> float:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("Invalid %s=%r; using %ss", name, raw, default)
        return default
    if value <= 0:
        logger.warning("Non-positive %s=%r; using %ss", name, raw, default)
        return default
    return value


def cooldown_seconds(category: str) -> float:
    if category in (_AUTH, _QUOTA):
        return _env_seconds("TAVILY_KEY_COOLDOWN_SECONDS", 900.0)
    if category == _RATE_LIMIT:
        return _env_seconds("TAVILY_KEY_RATE_LIMIT_COOLDOWN_SECONDS", 60.0)
    return 0.0


class TavilyKeyPool:
    """Shared key pool with rotation, per-key exclusivity, and cooldowns."""

    def __init__(
        self,
        keys: list[str],
        *,
        cache: Any = _DEFAULT_CACHE,
        wait_timeout: Optional[float] = None,
    ):
        unique = list(dict.fromkeys(k for k in keys if k))
        self.keys = [_make_key(value, index) for index, value in enumerate(unique)]
        self._locks = {key.digest: asyncio.Lock() for key in self.keys}
        self._local_cursor = 0
        self._local_cooldowns: dict[str, dict[str, Any]] = {}
        self._wait_timeout = (
            wait_timeout
            if wait_timeout is not None
            else _env_seconds("TAVILY_KEY_WAIT_SECONDS", _DEFAULT_WAIT_SECONDS)
        )
        if cache is _DEFAULT_CACHE:
            from src.utils.cache import get_cache_client

            cache = get_cache_client()
        self._cache = cache

    def __len__(self) -> int:
        return len(self.keys)

    def _cooldown_key(self, key: TavilyKey) -> str:
        return f"tavily:key:{key.digest}:cooldown"

    def _lease_key(self, key: TavilyKey) -> str:
        return f"tavily:key:{key.digest}:lease"

    def _redact(self, text: str) -> str:
        for key in self.keys:
            if key.value in text:
                text = text.replace(key.value, key.fingerprint)
        return text

    async def _next_index(self) -> int:
        count = len(self.keys)
        cache = self._cache
        if cache is not None:
            try:
                bumped = await cache.bump(_CURSOR_KEY, ttl=86400)
            except Exception:
                bumped = None
            if bumped is not None:
                return (int(bumped) - 1) % count
        index = self._local_cursor % count
        self._local_cursor = (index + 1) % count
        return index

    async def _cooldown(self, key: TavilyKey) -> Optional[dict[str, Any]]:
        now = time.time()
        local = self._local_cooldowns.get(key.digest)
        if local is not None:
            if float(local.get("until", 0)) > now:
                return local
            self._local_cooldowns.pop(key.digest, None)
        cache = self._cache
        if cache is None:
            return None
        try:
            record = await cache.get(self._cooldown_key(key))
        except Exception:
            return None
        if isinstance(record, dict) and float(record.get("until", 0)) > now:
            self._local_cooldowns[key.digest] = record
            return record
        return None

    async def _mark_cooldown(
        self, key: TavilyKey, category: str, seconds: float
    ) -> None:
        if seconds <= 0:
            return
        record = {"until": time.time() + seconds, "category": category}
        self._local_cooldowns[key.digest] = record
        cache = self._cache
        if cache is None:
            return
        try:
            await cache.set(
                self._cooldown_key(key), record, ttl=max(1, math.ceil(seconds))
            )
        except Exception:
            pass

    async def _try_acquire(
        self, key: TavilyKey
    ) -> Optional[tuple[asyncio.Lock, str, Optional[str], Any]]:
        lock = self._locks[key.digest]
        if lock.locked():
            return None
        await lock.acquire()
        cache = self._cache
        lock_key = self._lease_key(key)
        token: Optional[str] = None
        if cache is not None:
            candidate = uuid.uuid4().hex
            try:
                acquired = await cache.acquire_lock(lock_key, candidate, _LEASE_MS)
            except Exception:
                acquired = None
            if acquired is False:
                lock.release()
                return None
            if acquired is True:
                token = candidate
        return lock, lock_key, token, cache

    async def _release(
        self, lease: tuple[asyncio.Lock, str, Optional[str], Any]
    ) -> None:
        lock, lock_key, token, cache = lease
        try:
            if token is not None and cache is not None:
                try:
                    await cache.release_lock(lock_key, token)
                except Exception:
                    pass
        finally:
            lock.release()

    def _exhausted_error(
        self,
        attempts: list[FailureAttempt],
        cooling: dict[str, str],
        *,
        busy: bool = False,
    ) -> WebToolError:
        total = len(self.keys)
        if attempts:
            last = attempts[-1]
            detail = self._redact(
                f"{type(last.error).__name__}: {last.error or 'no detail'}"
            )[:_CLIP]
            message = f"All {total} Tavily keys unavailable; last error: {detail}"
            error_type = last.decision.web_error_type
            status = last.decision.http_status
            kind = f"tavily_{last.decision.category}"
        elif busy:
            message = f"All {total} Tavily keys unavailable (all keys busy)"
            error_type = WebErrorType.PROVIDER_ERROR
            status = None
            kind = "tavily_keys_busy"
        else:
            categories = list(cooling.values())
            counts: dict[str, int] = {}
            for category in categories:
                counts[category] = counts.get(category, 0) + 1
            breakdown = ", ".join(f"{n} {name}" for name, n in sorted(counts.items()))
            suffix = f": {breakdown}" if breakdown else ""
            message = f"All {total} Tavily keys unavailable (cooling down{suffix})"
            if any(c == _QUOTA for c in categories):
                error_type = WebErrorType.BUDGET_EXCEEDED
            elif any(c == _AUTH for c in categories):
                error_type = WebErrorType.FORBIDDEN
            elif categories:
                error_type = WebErrorType.RATE_LIMITED
            else:
                error_type = WebErrorType.PROVIDER_ERROR
            status = None
            kind = "tavily_keys_cooling_down"
        return WebToolError(
            WebError(
                type=error_type,
                message=message,
                http_status=status,
                retryable=True,
                provider_fault=True,
                native_kind=kind,
            )
        )

    async def execute(
        self, operation: Callable[[TavilyKey], Awaitable[T]]
    ) -> T:
        """Run ``operation`` on the next available key, rotating on key faults."""
        if not self.keys:
            raise WebToolError(
                WebError(
                    type=WebErrorType.PROVIDER_ERROR,
                    message="No Tavily API keys configured",
                    retryable=True,
                    provider_fault=True,
                )
            )

        start = await self._next_index()
        order = [
            self.keys[(start + offset) % len(self.keys)]
            for offset in range(len(self.keys))
        ]
        tried: set[str] = set()
        attempts: list[FailureAttempt] = []
        cooling_seen: dict[str, str] = {}
        transient_failures = 0
        deadline: Optional[float] = None

        while True:
            candidates: list[TavilyKey] = []
            for key in order:
                if key.digest in tried:
                    continue
                cooldown = await self._cooldown(key)
                if cooldown is not None:
                    cooling_seen[key.digest] = str(
                        cooldown.get("category") or _QUOTA
                    )
                    continue
                candidates.append(key)

            if not candidates:
                raise self._exhausted_error(attempts, cooling_seen)

            acquired_any = False
            for key in candidates:
                lease = await self._try_acquire(key)
                if lease is None:
                    continue
                acquired_any = True
                try:
                    # Another worker may have cooled it while we waited.
                    cooldown = await self._cooldown(key)
                    if cooldown is not None:
                        cooling_seen[key.digest] = str(
                            cooldown.get("category") or _QUOTA
                        )
                        continue
                    tried.add(key.digest)
                    try:
                        return await operation(key)
                    except Exception as exc:
                        decision = classify_tavily_failure(exc)
                        if not decision.rotate:
                            raise
                        attempts.append(
                            FailureAttempt(key=key, decision=decision, error=exc)
                        )
                        if decision.category == _TRANSIENT:
                            transient_failures += 1
                            logger.warning(
                                "Tavily key %s failed transiently (%s); trying next key",
                                key.fingerprint,
                                self._redact(str(exc) or type(exc).__name__)[:120],
                            )
                            if transient_failures >= 2:
                                raise
                            continue
                        seconds = cooldown_seconds(decision.category)
                        await self._mark_cooldown(key, decision.category, seconds)
                        logger.warning(
                            "Tavily key %s unavailable (%s%s); cooling down %ss and rotating",
                            key.fingerprint,
                            decision.category,
                            f" HTTP {decision.http_status}"
                            if decision.http_status
                            else "",
                            int(seconds) if seconds else 0,
                        )
                finally:
                    await self._release(lease)

            if not acquired_any:
                now = asyncio.get_running_loop().time()
                if deadline is None:
                    deadline = now + self._wait_timeout
                if now >= deadline:
                    raise self._exhausted_error(
                        attempts, cooling_seen, busy=True
                    )
                await asyncio.sleep(0.05)


_pools: dict[tuple[tuple[str, ...], Any], TavilyKeyPool] = {}


def get_tavily_key_pool(api_key: Optional[str] = None) -> Optional[TavilyKeyPool]:
    """Return the process/loop-shared pool for the configured keys."""
    keys = (
        split_tavily_keys(api_key)
        if api_key is not None
        else parse_tavily_keys()
    )
    if not keys:
        return None
    try:
        loop: Any = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    cache_key = (tuple(keys), loop)
    pool = _pools.get(cache_key)
    if pool is None:
        pool = TavilyKeyPool(keys)
        _pools[cache_key] = pool
    return pool
