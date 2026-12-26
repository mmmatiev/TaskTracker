"""Пороги этапа 10: alert по проверке Core и warning по отказам входа.

События читаются из JSONL. Решение считается по меткам времени в журнале.
Отправка идёт только на локальный приёмник, поля ограничены белым списком.
"""

import argparse
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import redact

ALLOW = (
    "kind",
    "rule",
    "node",
    "service",
    "instance",
    "outcome",
    "account",
    "count",
    "since",
    "at",
    "recovered_at",
    "correlation_id",
    "window_seconds",
    "replica",
    "message",
    "id",
)


def parse_ts(value):
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_events(inbox):
    events = []
    root = Path(inbox)
    if not root.exists():
        return events
    for path in sorted(root.glob("*/*.jsonl")):
        if path.name == "watcher-sent.jsonl":
            continue
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict):
                continue
            if item.get("origin") == "watcher" or item.get("kind") in ("alert", "warning"):
                continue
            item["_source"] = f"{path}:{line_no}"
            events.append(item)
    return events


def haproxy_state(message):
    if not isinstance(message, str):
        return None, None
    marker = "Server core_api/"
    if marker not in message:
        return None, None
    tail = message.split(marker, 1)[1]
    replica, _, rest = tail.partition(" ")
    if " is DOWN" in f" {rest}" or rest.startswith("is DOWN"):
        return replica.strip(), "down"
    if " is UP" in f" {rest}" or rest.startswith("is UP"):
        return replica.strip(), "up"
    return None, None


def evaluate(events, alert_window, auth_window, auth_threshold):
    checks = {}
    auth = {}
    for item in events:
        moment = parse_ts(item.get("ts"))
        if moment is None:
            continue
        message = item.get("message") if isinstance(item.get("message"), str) else ""
        replica, state = haproxy_state(message)
        if item.get("check") == "core" and item.get("replica"):
            replica = str(item["replica"])
            outcome = str(item.get("outcome", "")).lower()
            state = (
                "down"
                if outcome in ("down", "fail", "failed")
                else "up"
                if outcome in ("up", "ok")
                else state
            )
        if replica and state:
            bucket = checks.setdefault(
                replica,
                {
                    "node": item.get("node") or "C",
                    "service": "haproxy",
                    "events": [],
                },
            )
            bucket["events"].append((moment, state, str(item.get("correlation_id") or "none")))
        if item.get("event") == "auth_failure" and item.get("account"):
            account = str(item["account"])
            bucket = auth.setdefault(
                account,
                {
                    "node": item.get("node") or "unknown",
                    "service": item.get("service") or "core",
                    "instance": item.get("instance") or "unknown",
                    "events": [],
                },
            )
            bucket["events"].append((moment, str(item.get("correlation_id") or "none")))

    notices = []
    for replica, bucket in sorted(checks.items()):
        ordered = sorted(bucket["events"])
        streak_start = None
        last_down = None
        correlation = "none"
        for moment, state, corr in ordered:
            if state == "down":
                if streak_start is None:
                    streak_start = moment
                    correlation = corr
                last_down = moment
                if last_down - streak_start >= timedelta(seconds=alert_window):
                    notice = {
                        "id": f"core_check_down_2m|{replica}|{iso(streak_start)}",
                        "kind": "alert",
                        "rule": "core_check_down_2m",
                        "node": bucket["node"],
                        "service": "haproxy",
                        "instance": replica,
                        "replica": replica,
                        "outcome": "down",
                        "since": iso(streak_start),
                        "at": iso(last_down),
                        "correlation_id": correlation,
                        "window_seconds": alert_window,
                        "message": f"replica {replica} failed checks for {alert_window}s",
                    }
                    notices.append(notice)
                    recovered = next(
                        (
                            item_ts
                            for item_ts, item_state, _corr in ordered
                            if item_state == "up" and item_ts >= last_down
                        ),
                        None,
                    )
                    if recovered is not None:
                        follow = dict(notice)
                        follow["id"] = f"core_check_recovered|{replica}|{iso(streak_start)}"
                        follow["rule"] = "core_check_recovered"
                        follow["outcome"] = "recovered"
                        follow["recovered_at"] = iso(recovered)
                        follow["message"] = f"replica {replica} recovered"
                        notices.append(follow)
                    break
            else:
                streak_start = None
                last_down = None

    span = timedelta(seconds=auth_window)
    for account, bucket in sorted(auth.items()):
        ordered = sorted(bucket["events"])
        times = [item[0] for item in ordered]
        for index, start in enumerate(times):
            window = [item for item in ordered if start <= item[0] <= start + span]
            if len(window) >= auth_threshold:
                notices.append(
                    {
                        "id": f"auth_failure_5_per_minute|{account}|{iso(start)}",
                        "kind": "warning",
                        "rule": "auth_failure_5_per_minute",
                        "node": bucket["node"],
                        "service": bucket["service"],
                        "instance": bucket["instance"],
                        "account": account,
                        "count": len(window),
                        "outcome": "deny",
                        "since": iso(start),
                        "at": iso(window[-1][0]),
                        "correlation_id": window[-1][1],
                        "window_seconds": auth_window,
                        "message": f"account {account} denied {len(window)} times in {auth_window}s",
                    }
                )
                break
    return notices


def load_sent(path):
    sent = set()
    file_path = Path(path)
    if not file_path.exists():
        return sent
    for line in file_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and item.get("id"):
            sent.add(item["id"])
    return sent


def payload(notice):
    keys = redact.load_keys()
    body = {key: notice[key] for key in ALLOW if key in notice}
    return redact.scrub_obj(body, keys)


def deliver(url, ca_file, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    context = ssl.create_default_context(cafile=ca_file)
    with urllib.request.urlopen(request, context=context, timeout=5) as response:
        response.read()
        return response.status


def append_state(path, body):
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    record = dict(body)
    record["origin"] = "watcher"
    record["ts"] = body.get("at")
    with file_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def run_once(inbox, state, url, ca_file, dry_run, alert_window, auth_window, auth_threshold):
    notices = evaluate(load_events(inbox), alert_window, auth_window, auth_threshold)
    sent = load_sent(state)
    fresh = [item for item in notices if item["id"] not in sent]
    for notice in fresh:
        body = payload(notice)
        if dry_run or not url:
            print(json.dumps(body, ensure_ascii=False))
            continue
        try:
            deliver(url, ca_file, body)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(
                f"delivery failed rule={body.get('rule')} instance={body.get('instance')} error={exc.__class__.__name__}"
            )
            continue
        append_state(state, body)
        print(
            f"delivered kind={body.get('kind')} rule={body.get('rule')} instance={body.get('instance') or body.get('account')}"
        )
    return fresh


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inbox", default=os.environ.get("AXIS_INBOX", "/inbox"))
    parser.add_argument(
        "--state", default=os.environ.get("AXIS_ALERT_STATE", "/inbox/D/watcher-sent.jsonl")
    )
    parser.add_argument("--url", default=os.environ.get("AXIS_ALERT_URL", ""))
    parser.add_argument("--ca", default=os.environ.get("AXIS_ALERT_CA", ""))
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--alert-window", type=int, default=int(os.environ.get("AXIS_ALERT_WINDOW", "120"))
    )
    parser.add_argument(
        "--auth-window", type=int, default=int(os.environ.get("AXIS_AUTH_WINDOW", "60"))
    )
    parser.add_argument(
        "--auth-threshold", type=int, default=int(os.environ.get("AXIS_AUTH_THRESHOLD", "5"))
    )
    args = parser.parse_args()
    while True:
        run_once(
            args.inbox,
            args.state,
            "" if args.dry_run else args.url,
            args.ca,
            args.dry_run,
            args.alert_window,
            args.auth_window,
            args.auth_threshold,
        )
        if args.once:
            return
        time.sleep(5)


if __name__ == "__main__":
    main()
