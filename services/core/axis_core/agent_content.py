"""MCP size limit: shrink pages, fragment JSON, compact write receipts."""

import base64
import hashlib
import hmac
import json

from fastapi import HTTPException

LIMIT = 262144 - 2048
# Space for JSON-RPC envelope, including an escaped request ID (max. 256 characters).
_PAGE = ("items", "intervals", "day_tasks", "slots", "busy")
_IDS = ("task_id", "attempt_id", "result_version_id", "decision_id", "resource_id")
_NEST = (
    ("task", "task_id"),
    ("attempt", "attempt_id"),
    ("result", "result_version_id"),
    ("decision", "decision_id"),
)


def _dump(value, sort=False):
    return json.dumps(value, ensure_ascii=False, sort_keys=sort, separators=(",", ":"))


def _size(value):
    text = _dump(value)
    body = {
        "isError": False,
        "structuredContent": value,
        "content": [{"type": "text", "text": text}],
    }
    return len(_dump(body).encode())


def _hash(value):
    raw = value if isinstance(value, (bytes, bytearray)) else _dump(value, True).encode()
    return hashlib.sha256(raw).hexdigest()


def _reset():
    raise HTTPException(410, "RESET_REQUIRED")


def _sign(payload, secret):
    if not secret:
        _reset()
    raw = _dump(payload, True).encode()
    mac = hmac.new(secret.encode(), raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac + raw).decode()


def _unsign(token, secret):
    try:
        if not secret or not isinstance(token, str) or len(token) > 2048:
            _reset()
        data = base64.b64decode(token.encode(), altchars=b"-_", validate=True)
        mac, raw = data[:32], data[32:]
        expect = hmac.new(secret.encode(), raw, hashlib.sha256).digest()
        if base64.urlsafe_b64encode(data).decode() != token or not hmac.compare_digest(mac, expect):
            _reset()
        payload = json.loads(raw)
        return payload if isinstance(payload, dict) else _reset()
    except HTTPException:
        raise
    except (ValueError, TypeError, json.JSONDecodeError):
        _reset()


def _count(dto):
    if not isinstance(dto, dict):
        return 0
    total = 0
    for key, value in dto.items():
        if key in _PAGE and isinstance(value, list):
            total += len(value)
        elif isinstance(value, dict) and isinstance(value.get("items"), list):
            total += len(value["items"])
        elif key == "sections" and isinstance(value, dict):
            total += sum(
                len(p["items"])
                for p in value.values()
                if isinstance(p, dict) and isinstance(p.get("items"), list)
            )
    return total


def _version(dto):
    if not isinstance(dto, dict):
        return None
    task = dto.get("task") if isinstance(dto.get("task"), dict) else {}
    for value in (
        dto.get("version"),
        dto.get("current_context_version"),
        task.get("version"),
        dto.get("as_of"),
    ):
        if value is not None:
            return value
    return None


def _call(fetch, args, limit=None, as_of=None):
    call = dict(args)
    if limit is not None:
        call["limit"] = limit
    if as_of is not None:
        call["as_of"] = as_of
    return fetch(call)


def _part(operation, args, secret, dto, limit, offset):
    blob = _dump(dto).encode()
    if offset < 0 or offset >= len(blob) or (offset and blob[offset] & 0xC0 == 0x80):
        _reset()
    base = {
        "ah": _hash(args),
        "as_of": dto.get("as_of") if isinstance(dto, dict) else None,
        "lim": limit,
        "op": operation,
        "ph": _hash(blob),
        "ver": _version(dto),
    }
    lo, hi, best = offset + 1, len(blob), None
    while lo <= hi:
        mid = (lo + hi) // 2
        end = min(len(blob), mid)
        while end > offset and end < len(blob) and blob[end] & 0xC0 == 0x80:
            end -= 1
        if end <= offset:
            lo = mid + 1
            continue
        more = end < len(blob)
        body = {
            "fragment": blob[offset:end].decode(),
            "next_content_cursor": _sign(dict(base, off=end), secret) if more else None,
            "truncated": more,
        }
        if body["fragment"] and _size(body) <= LIMIT:
            best, lo = body, mid + 1
        else:
            hi = mid - 1
    return best or _reset()


def read(operation, args, secret, fetch):
    args = dict(args or {})
    cursor = args.pop("content_cursor", None)
    if cursor:
        payload = _unsign(cursor, secret)
        if payload.get("op") != operation or payload.get("ah") != _hash(args):
            _reset()
        dto = _call(fetch, args, payload.get("lim"), payload.get("as_of"))
        blob = _dump(dto).encode()
        as_of = dto.get("as_of") if isinstance(dto, dict) else None
        offset = payload.get("off")
        if (
            payload.get("ph") != _hash(blob)
            or payload.get("ver") != _version(dto)
            or payload.get("as_of") != as_of
        ):
            _reset()
        if not isinstance(offset, int) or isinstance(offset, bool):
            _reset()
        return _part(operation, args, secret, dto, payload.get("lim"), offset)
    dto = _call(fetch, args)
    as_of = dto.get("as_of") if isinstance(dto, dict) else None
    limit = args.get("limit")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        limit = _count(dto) or 20
    while _size(dto) > LIMIT and _count(dto) > 1 and limit > 1:
        limit = max(1, min(limit, _count(dto)) // 2)
        dto = _call(fetch, args, limit, as_of)
        as_of = (
            as_of if as_of is not None else (dto.get("as_of") if isinstance(dto, dict) else None)
        )
    if _size(dto) <= LIMIT:
        return dto
    return _part(operation, args, secret, dto, limit if _count(dto) else None, 0)


def compact(result, args):
    if not isinstance(result, dict) or _size(result) <= LIMIT:
        return result
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    ids = {
        key: src[key]
        for src in (args, data)
        if isinstance(src, dict)
        for key in _IDS
        if src.get(key) is not None
    }
    for name, key in _NEST:
        obj = data.get(name)
        if isinstance(obj, dict) and obj.get("id") is not None:
            ids.setdefault(key, obj["id"])
            if name == "attempt" and obj.get("task_id") is not None:
                ids.setdefault("task_id", obj["task_id"])
    if data.get("id") is not None:
        ids.setdefault(
            "task_id" if "title" in data or "status" in data else "resource_id", data["id"]
        )
    task = data.get("task") if isinstance(data.get("task"), dict) else {}
    if (task.get("title") is not None or "title" in data) and ids.get("task_id"):
        ids["read_tool"] = "get_task"
    elif ids.get("task_id") and ids.get("attempt_id"):
        ids["read_tool"] = "get_task_context"
    elif ids.get("task_id"):
        ids["read_tool"] = "get_task"
    return {
        "operation_id": result.get("operation_id"),
        "committed_at": result.get("committed_at"),
        "versions": result.get("versions") or [],
        "data": dict(compact=True, **ids),
    }
