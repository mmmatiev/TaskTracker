"""Redis cache-aside for project cards, task cards and immutable context revisions."""

from functools import lru_cache
import json
import os
import time

import redis

from axis_core.dependencies import password

PROJECT_TTL = 60
TASK_TTL = 60
CONTEXT_TTL = 120
POOL_SIZE = 8
REDIS_TIMEOUT = 0.25
SKIP_SECONDS = 1.0

_skip_until = 0.0


def generation():
    return os.environ.get("AXIS_CACHE_GENERATION", "").strip()


def project_key(workspace_id, project_id, version):
    return f"axis:v1:{generation()}:{workspace_id}:project:{project_id}:v{version}"


def context_key(workspace_id, project_id, revision):
    return f"axis:v1:{generation()}:{workspace_id}:project:{project_id}:context:{revision}"


def task_key(workspace_id, task_id, version):
    return f"axis:v1:{generation()}:{workspace_id}:task:{task_id}:v{version}"


@lru_cache(maxsize=1)
def _client():
    return redis.Redis(
        host="redis",
        port=6379,
        username="default",
        password=password("redis"),
        ssl=True,
        ssl_ca_certs="/run/axis/ca.crt",
        ssl_cert_reqs="required",
        ssl_check_hostname=True,
        max_connections=POOL_SIZE,
        socket_connect_timeout=REDIS_TIMEOUT,
        socket_timeout=REDIS_TIMEOUT,
        decode_responses=True,
    )


def _mark_down():
    global _skip_until
    _skip_until = time.monotonic() + SKIP_SECONDS


def _usable():
    return bool(generation()) and time.monotonic() >= _skip_until


def get_json(key):
    if not key or not _usable():
        return None
    try:
        raw = _client().get(key)
        if not raw:
            return None
        value = json.loads(raw)
        return value if isinstance(value, dict) else None
    except (redis.RedisError, ValueError, OSError):
        _mark_down()
        return None


def set_json(key, value, ttl):
    if not key or not _usable():
        return
    try:
        _client().set(key, json.dumps(value, separators=(",", ":")), ex=ttl)
    except (redis.RedisError, ValueError, OSError):
        _mark_down()


def drop():
    """Delete Axis cache keys, including stale values. Leave unrelated Redis data."""
    deleted = 0
    client = _client()
    for key in client.scan_iter(match="axis:v1:*", count=200):
        deleted += int(client.delete(key) or 0)
    return deleted
