"""Fixed-window rate limiting: Redis when reachable, otherwise per process."""

import threading
import time
from typing import Callable

from fastapi import HTTPException, Request
from redis import Redis
from redis.exceptions import RedisError

from app.config import get_settings

WINDOW_SECONDS = 60
RETRY_REDIS_AFTER = 30

_lock = threading.Lock()
_counters: dict[str, tuple[int, int]] = {}
_redis: Redis | None = None
_redis_retry_at = 0.0


def _count_locally(key: str, window: int) -> int:
    with _lock:
        if len(_counters) > 10_000:
            for stale in [name for name, (seen, _) in _counters.items() if seen != window]:
                del _counters[stale]
        seen, count = _counters.get(key, (window, 0))
        count = count + 1 if seen == window else 1
        _counters[key] = (window, count)
        return count


def _count(key: str, window: int) -> int:
    global _redis, _redis_retry_at
    if time.monotonic() >= _redis_retry_at:
        try:
            if _redis is None:
                _redis = Redis.from_url(get_settings().redis_url, socket_connect_timeout=0.2, socket_timeout=0.2)
            name = f"marketos:rate:{key}:{window}"
            count = int(_redis.incr(name))
            if count == 1:
                _redis.expire(name, WINDOW_SECONDS * 2)
            return count
        except (RedisError, ValueError, OSError):
            _redis = None
            _redis_retry_at = time.monotonic() + RETRY_REDIS_AFTER
    return _count_locally(key, window)


def rate_limit(name: str, per_minute: int) -> Callable[[Request], None]:
    def dependency(request: Request) -> None:
        if not get_settings().rate_limit_enabled:
            return
        client = request.client.host if request.client else "unknown"
        now = int(time.time())
        if _count(f"{name}:{client}", now // WINDOW_SECONDS) > per_minute:
            raise HTTPException(
                status_code=429, detail="Too many requests. Wait a minute and try again.",
                headers={"Retry-After": str(WINDOW_SECONDS - now % WINDOW_SECONDS)},
            )

    return dependency
