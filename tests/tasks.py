"""Task workspace checks for an isolated rehearsal after projects 3.2."""

import http.client
import json
import os
import ssl
import threading
import uuid
from urllib.parse import quote

import access_sessions
from access import call
from smoke import compose, require

TASK_SUMMARY_FIELDS = {
    "id",
    "title",
    "status",
    "priority",
    "project_id",
    "section_id",
    "parent_id",
    "assignee_id",
    "plan_date",
    "due",
    "version",
    "active_attempt_id",
    "updated_at",
}
TASK_FIELDS = TASK_SUMMARY_FIELDS | {
    "description_md",
    "blocked_reason",
    "completed_at",
    "available_from",
    "links",
    "series_id",
    "series_local_date",
    "archived_at",
    "trashed_at",
    "created_by",
    "created_at",
    "children_progress",
}
CHECKLIST_FIELDS = {"id", "task_id", "text", "checked", "position", "checked_by", "checked_at"}
COMMENT_FIELDS = {"id", "task_id", "author_id", "created_at", "body_md", "links"}
HISTORY_FIELDS = {
    "id",
    "kind",
    "actor",
    "at",
    "operation_id",
    "task_id",
    "task_version",
    "attempt_id",
    "decision_id",
    "result_version_id",
    "data",
}
PAGE_FIELDS = {"items", "next_cursor", "truncated", "as_of"}
PREVIEW_FIELDS = {"affected_tasks", "warnings", "preview_token", "expires_at"}
OPEN_STATUSES = {"planned", "working", "paused", "blocked", "review"}
PROJECT_FIELDS = {
    "id",
    "name",
    "goal",
    "description_md",
    "status",
    "due",
    "version",
    "context_version",
    "task_counts",
    "created_at",
    "updated_at",
}
SECTION_FIELDS = {"id", "project_id", "name", "position", "version"}

INTERNAL = r"""
import json, sys
from uuid import UUID
from fastapi import HTTPException
from axis_core.cache import _client, task_key
from axis_core.db import connection
from axis_core.tasks import read_task, list_tasks

req = json.loads(sys.stdin.read())
actor = UUID(req["actor_id"])
try:
    with connection() as conn:
        if req["kind"] == "cached":
            row = conn.execute("SELECT workspace_id, id, version FROM task WHERE id=%s",
                               (UUID(req["task_id"]),)).fetchone()
            dto = bool(_client().exists(task_key(row["workspace_id"], row["id"], row["version"])))
        elif req["kind"] == "list":
            dto = list_tasks(conn, actor)
        else:
            dto = read_task(conn, actor, UUID(req["task_id"]))
except HTTPException as error:
    print(json.dumps({"status": error.status_code}))
except Exception:
    print(json.dumps({"status": 503}))
else:
    print(json.dumps({"status": 200, "data": dto}, default=str))
"""


def exercise(db, cookie=None, csrf=None, session=None):
    require(os.environ.get("COMPOSE_PROJECT_NAME", "").startswith("axis-test-"), "rehearsal only")
    if cookie is None or csrf is None or session is None:
        cookie, csrf, session = access_sessions.exercise(call, db, compose)
    owner = session["user_id"]

    def send(method, path, body=None, status=200, key=None):
        data, headers = call(method, path, status, body=body, cookie=cookie, csrf=csrf, key=key)
        return data, headers

    def get(path, status=200):
        data, _ = send("GET", path, status=status)
        return data

    def command(method, path, body, status=200, key=None):
        envelope, headers = send(method, path, body, status, key)
        if status < 400 and not path.endswith("/move/preview"):
            require(
                {"operation_id", "committed_at", "data", "versions"} <= set(envelope),
                f"{method} {path}: command envelope missing",
            )
            uuid.UUID(envelope["operation_id"])
            require(isinstance(envelope["versions"], list), "versions must be a list")
        return envelope, headers

    def fail(method, path, status, code, body=None, key=None):
        data, _ = send(method, path, body, status, key)
        require(data.get("error", {}).get("code") == code, f"{method} {path}: {data}")
        return data

    call("GET", "/tasks", 401)
    call("POST", "/tasks", 401, body={"title": "Черновик"})
    call("POST", "/tasks", 403, body={"title": "Черновик"}, cookie=cookie)
    ctx = catalog(send, get, command, fail, owner, cookie, csrf)
    tree(get, command, fail, ctx)
    cards(get, command, fail, owner, ctx)
    moves(get, command, fail, ctx)
    lifecycle(get, command, fail, ctx)
    tree_correctness(get, command, fail, ctx, cookie, csrf)
    counts_and_sections(get, command, fail, ctx)
    rights(send, get, command, fail, owner, ctx)
    print("Tasks, tree, cards, move, lifecycle, search, counts and rights OK")


def page(data):
    require(PAGE_FIELDS <= set(data), f"page fields missing: {data}")
    require(isinstance(data["items"], list), "page items")
    require(isinstance(data["truncated"], bool), "page truncated")
    return data


def task_summary(data):
    require(TASK_SUMMARY_FIELDS <= set(data), f"task summary missing: {data}")
    uuid.UUID(data["id"])
    require(data["priority"] in ("P1", "P2", "P3", "P4"), "priority")
    require(
        data["status"]
        in ("planned", "working", "paused", "blocked", "review", "done", "cancelled"),
        "status",
    )
    return data


def task_dto(data):
    require(TASK_FIELDS <= set(data), f"task fields missing: {data}")
    task_summary(data)
    require({"done", "total"} <= set(data["children_progress"]), "children_progress")
    require(isinstance(data["links"], list), "links")
    return data


def created(headers, path):
    location = headers.get("location", "")
    require(location == path or location.endswith(path), f"Location {location!r} != {path}")


def preview_data(payload):
    data = payload["data"] if isinstance(payload, dict) and "operation_id" in payload else payload
    require(PREVIEW_FIELDS <= set(data), f"preview fields missing: {payload}")
    require(isinstance(data["affected_tasks"], list), "affected_tasks")
    require(isinstance(data["warnings"], list), "warnings")
    require(isinstance(data["preview_token"], str) and data["preview_token"], "preview_token")
    return data


def ids_of(listed):
    return {item["id"] for item in page(listed)["items"]}


def find_title(get, path, title):
    listed = page(get(path + ("&" if "?" in path else "?") + "q=" + quote(title) + "&limit=100"))
    match = [item for item in listed["items"] if item["title"] == title]
    require(match, f"{title} missing from {path}")
    return task_summary(match[0])


def catalog(send, get, command, fail, owner, cookie, csrf):
    tag = uuid.uuid4().hex[:8]
    fail("POST", "/tasks", 422, "VALIDATION_ERROR", {"title": ""})
    fail("POST", "/tasks", 422, "VALIDATION_ERROR", {"title": "Я" * 201})
    fail("POST", "/tasks", 422, "VALIDATION_ERROR", {"title": "Черновик", "created_by": owner})
    fail("POST", "/tasks", 422, "VALIDATION_ERROR", {"title": "Черновик", "priority": "P9"})
    fail(
        "POST",
        "/tasks",
        422,
        "VALIDATION_ERROR",
        {"title": "Черновик", "due": {"kind": "date", "date": "2026-12-31"}},
    )

    inbox_title = "Входящая запись " + tag
    body = {"title": inbox_title}
    key = str(uuid.uuid4())
    envelope, headers = command("POST", "/tasks", body, 201, key)
    inbox = task_dto(envelope["data"])
    created(headers, "/api/v1/tasks/" + inbox["id"])
    require(inbox["title"] == inbox_title and inbox["status"] == "planned", "created inbox")
    require(inbox["priority"] == "P3" and inbox["version"] == 1, "inbox defaults")
    require(inbox["project_id"] is None and inbox["parent_id"] is None, "personal inbox")
    require(inbox["assignee_id"] == owner and inbox["created_by"] == owner, "creator assignee")
    require(inbox["active_attempt_id"] is None, "no attempt on create")
    replay, replay_headers = command("POST", "/tasks", body, 201, key)
    require(replay["data"] == inbox and replay["operation_id"] == envelope["operation_id"], "retry")
    created(replay_headers, "/api/v1/tasks/" + inbox["id"])
    fail("POST", "/tasks", 409, "IDEMPOTENCY_MISMATCH", {"title": "Другое " + tag}, key)

    listed = page(get("/tasks?project_id=inbox&limit=100"))
    require(inbox["id"] in ids_of(listed), "inbox list")
    found = find_title(get, "/tasks", inbox_title)
    require(found["id"] == inbox["id"], "search by title")
    first = page(get("/tasks?limit=1"))
    if first["truncated"]:
        require(first["next_cursor"], "task page cursor")
        rest = page(get("/tasks?cursor=" + first["next_cursor"]))
        require(isinstance(rest["items"], list), "task page continuation")
        fail(
            "GET",
            "/tasks?cursor=" + first["next_cursor"] + "&status=planned",
            422,
            "INVALID_CURSOR",
        )
    fail("GET", "/tasks?limit=0", 422, "VALIDATION_ERROR")
    fail("GET", "/tasks/" + str(uuid.uuid4()), 404, "NOT_FOUND")
    current = task_dto(get("/tasks/" + inbox["id"]))
    require(current["id"] == inbox["id"] and "operation_id" not in current, "GET returns DTO")

    stale = {"expected_version": 1, "patch": {"title": "Входящая правка " + tag}}
    patched = task_dto(command("PATCH", "/tasks/" + inbox["id"], stale)[0]["data"])
    require(patched["title"] == stale["patch"]["title"] and patched["version"] == 2, "rename")
    fail("PATCH", "/tasks/" + inbox["id"], 409, "VERSION_CONFLICT", stale)
    fail(
        "PATCH",
        "/tasks/" + inbox["id"],
        422,
        "VALIDATION_ERROR",
        {"expected_version": 2, "patch": {"status": "done"}},
    )
    cleared = task_dto(
        command(
            "PATCH",
            "/tasks/" + inbox["id"],
            {
                "expected_version": 2,
                "patch": {
                    "priority": "P1",
                    "plan_date": "2026-12-21",
                    "due": {"kind": "date", "date": "2026-12-31", "timezone": "Europe/Moscow"},
                    "description_md": "Описание входящей записи " + tag,
                    "links": [{"url": "https://example.edu/note", "label": "Заметка"}],
                },
            },
        )[0]["data"]
    )
    require(cleared["priority"] == "P1" and cleared["version"] == 3, "priority and plan")
    require(cleared["due"]["kind"] == "date" and cleared["plan_date"] == "2026-12-21", "dates")
    require(cleared["links"] and cleared["links"][0]["source_kind"] == "external_link", "link")
    p1 = page(get("/tasks?priority=P1&limit=100"))
    require(inbox["id"] in ids_of(p1), "priority filter")
    require(all(item["priority"] == "P1" for item in p1["items"]), "priority page")
    due_page = page(get("/tasks?due_from=2026-12-01&due_until=2027-01-01&limit=100"))
    require(inbox["id"] in ids_of(due_page), "due filter")
    assignee = page(get("/tasks?assignee_id=" + owner + "&limit=100"))
    require(inbox["id"] in ids_of(assignee), "assignee filter")
    history_path = "/tasks/" + inbox["id"] + "/history?limit=100"
    before = page(get(history_path))
    operation_id = concurrent(cookie, csrf, inbox["id"], cleared["version"], tag)
    after = page(get(history_path))
    require(not before["truncated"] and not after["truncated"], "N1 needs full fixture history")
    require(len(after["items"]) == len(before["items"]) + 1, "N1 exactly one new event")
    require(
        [e["task_version"] for e in after["items"] if e["operation_id"] == operation_id]
        == [cleared["version"] + 1],
        "N1 winner history",
    )
    reread = task_dto(get("/tasks/" + inbox["id"]))
    require(reread["version"] == cleared["version"] + 1, "one concurrent write")
    return {
        "tag": tag,
        "inbox": reread,
        "owner": owner,
    }


def concurrent(cookie, csrf, task_id, version, tag):
    results = [None, None]

    def worker(index, title):
        try:
            results[index] = raw_call(
                "PATCH",
                "/tasks/" + task_id,
                {"expected_version": version, "patch": {"title": title}},
                cookie,
                csrf,
            )
        except Exception as error:
            results[index] = error

    threads = [
        threading.Thread(target=worker, args=(0, "Параллельная А " + tag)),
        threading.Thread(target=worker, args=(1, "Параллельная Б " + tag)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    require(all(not isinstance(item, Exception) for item in results), f"concurrent: {results}")
    statuses = [item[0] for item in results]
    require(statuses.count(200) == 1 and statuses.count(409) == 1, f"N1 statuses {statuses}")
    winner = next(item for item in results if item[0] == 200)
    loser = next(item for item in results if item[0] == 409)
    require(loser[1].get("error", {}).get("code") == "VERSION_CONFLICT", "loser conflict")
    replay = raw_call(
        "PATCH",
        "/tasks/" + task_id,
        {"expected_version": version, "patch": {"title": winner[1]["data"]["title"]}},
        cookie,
        csrf,
        winner[2],
    )
    require(replay[0] == 200, "winner retry status")
    require(replay[1]["operation_id"] == winner[1]["operation_id"], "winner retry")
    require(replay[1]["data"]["version"] == winner[1]["data"]["version"], "retry keeps version")
    return winner[1]["operation_id"]


def raw_call(method, path, body, cookie, csrf, key=None):
    base = os.environ.get("AXIS_ORIGIN", "https://localhost")
    used = str(key or uuid.uuid4())
    conn = http.client.HTTPSConnection(
        base.removeprefix("https://"),
        timeout=12,
        context=ssl.create_default_context(cafile=".local/ca.crt"),
    )
    headers = {
        "Origin": base,
        "Cookie": cookie,
        "X-CSRF-Token": csrf,
        "Idempotency-Key": used,
        "Content-Type": "application/json",
    }
    try:
        conn.request(method, "/api/v1" + path, json.dumps(body), headers)
        response = conn.getresponse()
        data = json.loads(response.read())
        return response.status, data, used
    finally:
        conn.close()


def tree(get, command, fail, ctx):
    tag = ctx["tag"]
    project = command("POST", "/projects", {"name": "Задачи " + tag}, 201)[0]["data"]
    require(PROJECT_FIELDS <= set(project), "project fields")
    other = command("POST", "/projects", {"name": "Чужой контур " + tag}, 201)[0]["data"]
    section = command(
        "POST",
        "/projects/" + project["id"] + "/sections",
        {"expected_version": project["version"], "name": "Основной " + tag},
        201,
    )[0]["data"]
    require(SECTION_FIELDS <= set(section), "section fields")
    dest = command(
        "POST",
        "/projects/" + project["id"] + "/sections",
        {"expected_version": section["project_version"], "name": "Запасной " + tag},
        201,
    )[0]["data"]
    parent_title = "Родитель " + tag
    parent = task_dto(
        command(
            "POST",
            "/tasks",
            {
                "title": parent_title,
                "project_id": project["id"],
                "section_id": section["id"],
                "priority": "P2",
            },
            201,
        )[0]["data"]
    )
    require(
        parent["project_id"] == project["id"] and parent["section_id"] == section["id"], "placed"
    )
    fail(
        "POST",
        "/tasks",
        422,
        "VALIDATION_ERROR",
        {"title": "Ребёнок без версии " + tag, "parent_id": parent["id"]},
    )
    fail(
        "POST",
        "/tasks",
        409,
        "VERSION_CONFLICT",
        {
            "title": "Ребёнок устарел " + tag,
            "parent_id": parent["id"],
            "expected_parent_version": parent["version"] + 9,
        },
    )
    child_title = "Подзадача " + tag
    child = task_dto(
        command(
            "POST",
            "/tasks",
            {
                "title": child_title,
                "parent_id": parent["id"],
                "expected_parent_version": task_dto(get("/tasks/" + parent["id"]))["version"],
            },
            201,
        )[0]["data"]
    )
    require(child["parent_id"] == parent["id"], "child parent")
    require(child["project_id"] == project["id"], "child stays in parent project")
    parent_before = parent["version"]
    parent = task_dto(get("/tasks/" + parent["id"]))
    require(parent["version"] == parent_before + 1, "parent version after child")
    require(parent["children_progress"]["total"] >= 1, "parent progress total")
    roots = page(get("/tasks?project_id=" + project["id"] + "&parent_id=root&limit=100"))
    require(parent["id"] in ids_of(roots) and child["id"] not in ids_of(roots), "root filter")
    kids = page(get("/tasks?parent_id=" + parent["id"] + "&limit=100"))
    require(child["id"] in ids_of(kids), "child filter")
    grandchild = task_dto(
        command(
            "POST",
            "/tasks",
            {
                "title": "Внук " + tag,
                "parent_id": child["id"],
                "expected_parent_version": child["version"],
            },
            201,
        )[0]["data"]
    )
    require(grandchild["parent_id"] == child["id"], "grandchild")
    parent = task_dto(get("/tasks/" + parent["id"]))
    fail(
        "POST",
        "/tasks/" + parent["id"] + "/move/preview",
        409,
        "CYCLE_DETECTED",
        {
            "expected_version": parent["version"],
            "project_id": project["id"],
            "section_id": parent["section_id"],
            "parent_id": grandchild["id"],
        },
    )
    fail(
        "POST",
        "/tasks/" + parent["id"] + "/move/preview",
        409,
        "CYCLE_DETECTED",
        {
            "expected_version": parent["version"],
            "project_id": project["id"],
            "section_id": parent["section_id"],
            "parent_id": parent["id"],
        },
    )
    ctx.update(
        {
            "project": project,
            "other": other,
            "section": section,
            "dest": dest,
            "parent": parent,
            "child": task_dto(get("/tasks/" + child["id"])),
            "grandchild": grandchild,
        }
    )


def cards(get, command, fail, owner, ctx):
    tag = ctx["tag"]
    task = task_dto(get("/tasks/" + ctx["inbox"]["id"]))
    item_env, item_headers = command(
        "POST",
        "/tasks/" + task["id"] + "/checklist",
        {"expected_version": task["version"], "text": "Сверить список " + tag},
        201,
    )
    item = item_env["data"]
    require(CHECKLIST_FIELDS | {"task_version"} <= set(item), f"checklist create: {item}")
    created(item_headers, "/api/v1/tasks/" + task["id"] + "/checklist/" + item["id"])
    require(item["checked"] is False and item["task_id"] == task["id"], "unchecked item")
    require(item["task_version"] == task["version"] + 1, "checklist bumps task")
    listed = page(get("/tasks/" + task["id"] + "/checklist"))
    require(any(row["id"] == item["id"] for row in listed["items"]), "checklist page")
    checked = command(
        "PATCH",
        "/tasks/" + task["id"] + "/checklist/" + item["id"],
        {"expected_version": item["task_version"], "patch": {"checked": True}},
    )[0]["data"]
    require(CHECKLIST_FIELDS | {"task_version"} <= set(checked), "checklist patch")
    require(checked["checked"] is True and checked["checked_by"] == owner, "checked by owner")
    fail(
        "PATCH",
        "/tasks/" + task["id"] + "/checklist/" + item["id"],
        409,
        "VERSION_CONFLICT",
        {"expected_version": item["task_version"], "patch": {"text": "Старое"}},
    )
    renamed = command(
        "PATCH",
        "/tasks/" + task["id"] + "/checklist/" + item["id"],
        {"expected_version": checked["task_version"], "patch": {"text": "Сверить ещё раз " + tag}},
    )[0]["data"]
    deleted = command(
        "DELETE",
        "/tasks/" + task["id"] + "/checklist/" + item["id"],
        {"expected_version": renamed["task_version"]},
    )[0]["data"]
    require(deleted.get("id") == item["id"] and deleted.get("deleted") is True, "checklist delete")
    require(deleted.get("task_version") == renamed["task_version"] + 1, "delete bumps task")
    remaining = page(get("/tasks/" + task["id"] + "/checklist"))
    require(all(row["id"] != item["id"] for row in remaining["items"]), "item removed")

    current = task_dto(get("/tasks/" + task["id"]))
    comment_env, comment_headers = command(
        "POST",
        "/tasks/" + task["id"] + "/comments",
        {
            "expected_version": current["version"],
            "body_md": "Комментарий владельца " + tag,
            "links": [{"url": "https://example.edu/comment", "label": "Источник"}],
        },
        201,
    )
    comment = comment_env["data"]
    require(COMMENT_FIELDS | {"task_version"} <= set(comment), f"comment: {comment}")
    created(comment_headers, "/api/v1/tasks/" + task["id"] + "/comments/" + comment["id"])
    require(
        comment["author_id"] == owner and comment["task_version"] == current["version"] + 1,
        "comment",
    )
    comments = page(get("/tasks/" + task["id"] + "/comments"))
    require(any(row["id"] == comment["id"] for row in comments["items"]), "comment page")
    history = page(get("/tasks/" + task["id"] + "/history"))
    require(history["items"], "history not empty")
    require(HISTORY_FIELDS <= set(history["items"][0]), "history fields")
    require(all(row["task_id"] == task["id"] for row in history["items"]), "history task")
    first = page(get("/tasks/" + task["id"] + "/history?limit=1"))
    if first["truncated"]:
        require(first["next_cursor"], "history cursor")
        later = page(get("/tasks/" + task["id"] + "/history?cursor=" + first["next_cursor"]))
        require(later["items"], "history continuation")
    included = task_dto(get("/tasks/" + task["id"] + "?include=checklist"))
    require("checklist" in included, "include checklist")
    search = page(get("/search?q=" + quote(tag) + "&types=task&limit=100"))
    require(
        any(
            row.get("type") == "task" and row.get("task", {}).get("id") == task["id"]
            for row in search["items"]
        ),
        "search task",
    )
    mixed = page(get("/search?q=" + quote("Задачи " + tag) + "&limit=100"))
    require(
        any(
            row.get("type") == "project"
            and row.get("project", {}).get("id") == ctx["project"]["id"]
            for row in mixed["items"]
        )
        or any(row.get("type") == "task" for row in mixed["items"]),
        "search project or task",
    )
    fail("GET", "/search", 422, "VALIDATION_ERROR")
    fail("GET", "/search?q=" + quote("я" * 201), 422, "VALIDATION_ERROR")
    ctx["inbox"] = task_dto(get("/tasks/" + task["id"]))


def moves(get, command, fail, ctx):
    inbox = task_dto(get("/tasks/" + ctx["inbox"]["id"]))
    before = dict(inbox)
    preview_body = {
        "expected_version": inbox["version"],
        "project_id": ctx["project"]["id"],
        "section_id": ctx["section"]["id"],
        "parent_id": None,
    }
    preview_env, _ = command("POST", "/tasks/" + inbox["id"] + "/move/preview", preview_body)
    preview = preview_data(preview_env)
    require(any(row["id"] == inbox["id"] for row in preview["affected_tasks"]), "preview self")
    unchanged = task_dto(get("/tasks/" + inbox["id"]))
    require(
        unchanged["version"] == before["version"] and unchanged["project_id"] is None,
        "preview is read-only",
    )
    stale_patch = task_dto(
        command(
            "PATCH",
            "/tasks/" + inbox["id"],
            {"expected_version": inbox["version"], "patch": {"description_md": "Перед переносом"}},
        )[0]["data"]
    )
    fail(
        "POST",
        "/tasks/" + inbox["id"] + "/move",
        409,
        "VERSION_CONFLICT",
        {
            "expected_version": inbox["version"],
            "preview_token": preview["preview_token"],
            "confirm": True,
        },
    )
    fresh = preview_data(
        command(
            "POST",
            "/tasks/" + inbox["id"] + "/move/preview",
            {
                "expected_version": stale_patch["version"],
                "project_id": ctx["project"]["id"],
                "section_id": ctx["section"]["id"],
                "parent_id": None,
            },
        )[0]
    )
    moved = task_dto(
        command(
            "POST",
            "/tasks/" + inbox["id"] + "/move",
            {
                "expected_version": stale_patch["version"],
                "preview_token": fresh["preview_token"],
                "confirm": True,
            },
        )[0]["data"]
    )
    require(moved["project_id"] == ctx["project"]["id"], "moved to project")
    require(
        moved["section_id"] == ctx["section"]["id"] and moved["parent_id"] is None, "moved section"
    )
    inbox_ids = ids_of(page(get("/tasks?project_id=inbox&limit=100")))
    require(moved["id"] not in inbox_ids, "left inbox")
    project_ids = ids_of(page(get("/tasks?project_id=" + ctx["project"]["id"] + "&limit=100")))
    require(moved["id"] in project_ids, "visible in project")

    parent = task_dto(get("/tasks/" + ctx["parent"]["id"]))
    child = task_dto(get("/tasks/" + ctx["child"]["id"]))
    subtree = preview_data(
        command(
            "POST",
            "/tasks/" + parent["id"] + "/move/preview",
            {
                "expected_version": parent["version"],
                "project_id": ctx["project"]["id"],
                "section_id": ctx["dest"]["id"],
                "parent_id": None,
            },
        )[0]
    )
    affected = {row["id"] for row in subtree["affected_tasks"]}
    require({parent["id"], child["id"], ctx["grandchild"]["id"]} <= affected, "subtree preview")
    command(
        "PATCH",
        "/tasks/" + child["id"],
        {"expected_version": child["version"], "patch": {"title": child["title"] + " ·"}},
    )
    fail(
        "POST",
        "/tasks/" + parent["id"] + "/move",
        409,
        "VERSION_CONFLICT",
        {
            "expected_version": parent["version"],
            "preview_token": subtree["preview_token"],
            "confirm": True,
        },
    )
    parent = task_dto(get("/tasks/" + parent["id"]))
    ready = preview_data(
        command(
            "POST",
            "/tasks/" + parent["id"] + "/move/preview",
            {
                "expected_version": parent["version"],
                "project_id": ctx["project"]["id"],
                "section_id": ctx["dest"]["id"],
                "parent_id": None,
            },
        )[0]
    )
    relocated = task_dto(
        command(
            "POST",
            "/tasks/" + parent["id"] + "/move",
            {
                "expected_version": parent["version"],
                "preview_token": ready["preview_token"],
                "confirm": True,
            },
        )[0]["data"]
    )
    require(relocated["section_id"] == ctx["dest"]["id"], "parent section moved")
    child = task_dto(get("/tasks/" + child["id"]))
    require(
        child["section_id"] == ctx["child"]["section_id"]
        and child["project_id"] == ctx["project"]["id"],
        "same-project move preserves independent child section",
    )
    ctx["inbox"] = moved
    ctx["parent"] = relocated
    ctx["child"] = child


def lifecycle(get, command, fail, ctx):
    tag = ctx["tag"]
    leaf = task_dto(command("POST", "/tasks", {"title": "Личная работа " + tag}, 201)[0]["data"])
    started = task_dto(
        command(
            "POST",
            "/tasks/" + leaf["id"] + "/lifecycle",
            {"expected_version": leaf["version"], "action": "start"},
        )[0]["data"]
    )
    require(
        started["status"] == "working" and "operation_id" not in started, "lifecycle returns Task"
    )
    paused = task_dto(
        command(
            "POST",
            "/tasks/" + leaf["id"] + "/lifecycle",
            {"expected_version": started["version"], "action": "pause"},
        )[0]["data"]
    )
    require(paused["status"] == "paused", "pause")
    resumed = task_dto(
        command(
            "POST",
            "/tasks/" + leaf["id"] + "/lifecycle",
            {"expected_version": paused["version"], "action": "start"},
        )[0]["data"]
    )
    require(resumed["status"] == "working", "resume personal work")
    blocked_leaf = task_dto(command("POST", "/tasks", {"title": "Блокер " + tag}, 201)[0]["data"])
    fail(
        "POST",
        "/tasks/" + blocked_leaf["id"] + "/lifecycle",
        422,
        "VALIDATION_ERROR",
        {"expected_version": blocked_leaf["version"], "action": "block"},
    )
    blocked = task_dto(
        command(
            "POST",
            "/tasks/" + blocked_leaf["id"] + "/lifecycle",
            {
                "expected_version": blocked_leaf["version"],
                "action": "block",
                "reason": "Нет данных",
            },
        )[0]["data"]
    )
    require(blocked["status"] == "blocked" and blocked["blocked_reason"], "block reason")
    done = task_dto(
        command(
            "POST",
            "/tasks/" + leaf["id"] + "/lifecycle",
            {"expected_version": resumed["version"], "action": "complete"},
        )[0]["data"]
    )
    require(done["status"] == "done" and done["completed_at"], "complete leaf")
    reopened = task_dto(
        command(
            "POST",
            "/tasks/" + leaf["id"] + "/lifecycle",
            {"expected_version": done["version"], "action": "reopen"},
        )[0]["data"]
    )
    require(reopened["status"] in OPEN_STATUSES and reopened["completed_at"] is None, "reopen")

    parent = task_dto(get("/tasks/" + ctx["parent"]["id"]))
    child = task_dto(get("/tasks/" + ctx["child"]["id"]))
    require(child["status"] in OPEN_STATUSES, "open child")
    blocked_parent = fail(
        "POST",
        "/tasks/" + parent["id"] + "/lifecycle",
        409,
        "DEPENDENTS_OPEN",
        {"expected_version": parent["version"], "action": "complete"},
    )
    require(task_dto(get("/tasks/" + parent["id"]))["status"] in OPEN_STATUSES, "parent unchanged")
    details = blocked_parent.get("error", {}).get("details")
    if isinstance(details, dict):
        blob = json.dumps(details)
        require(child["id"] in blob or ctx["grandchild"]["id"] in blob, "dependents listed")
    left = task_dto(
        command(
            "POST",
            "/tasks/" + parent["id"] + "/lifecycle",
            {
                "expected_version": parent["version"],
                "action": "complete",
                "active_children_policy": "leave_open",
            },
        )[0]["data"]
    )
    require(left["status"] in OPEN_STATUSES, "leave_open keeps parent")
    parent = task_dto(get("/tasks/" + parent["id"]))
    closed_parent = task_dto(
        command(
            "POST",
            "/tasks/" + parent["id"] + "/lifecycle",
            {
                "expected_version": parent["version"],
                "action": "complete",
                "active_children_policy": "complete_parent_only",
            },
        )[0]["data"]
    )
    require(closed_parent["status"] == "done", "complete_parent_only")
    require(task_dto(get("/tasks/" + child["id"]))["status"] in OPEN_STATUSES, "child stays open")

    archived = task_dto(
        command(
            "POST",
            "/tasks/" + leaf["id"] + "/lifecycle",
            {"expected_version": reopened["version"], "action": "archive"},
        )[0]["data"]
    )
    require(archived["archived_at"], "archive stamp")
    active_ids = ids_of(page(get("/tasks?limit=100")))
    require(leaf["id"] not in active_ids, "archived hidden from default list")
    archived_ids = ids_of(page(get("/tasks?lifecycle=archived&limit=100")))
    require(leaf["id"] in archived_ids, "archived list")
    restored = task_dto(
        command(
            "POST",
            "/tasks/" + leaf["id"] + "/lifecycle",
            {"expected_version": archived["version"], "action": "restore"},
        )[0]["data"]
    )
    require(restored["archived_at"] is None, "restore archive")
    cancelled = task_dto(
        command(
            "POST",
            "/tasks/" + leaf["id"] + "/lifecycle",
            {"expected_version": restored["version"], "action": "cancel", "reason": "Не нужно"},
        )[0]["data"]
    )
    require(cancelled["status"] == "cancelled", "cancel")
    trashed = task_dto(
        command(
            "POST",
            "/tasks/" + leaf["id"] + "/lifecycle",
            {"expected_version": cancelled["version"], "action": "trash"},
        )[0]["data"]
    )
    require(trashed["trashed_at"], "trash stamp")
    require(leaf["id"] not in ids_of(page(get("/tasks?limit=100"))), "trash hidden")
    require(leaf["id"] in ids_of(page(get("/tasks?lifecycle=trash&limit=100"))), "trash list")
    revived = task_dto(
        command(
            "POST",
            "/tasks/" + leaf["id"] + "/lifecycle",
            {"expected_version": trashed["version"], "action": "restore"},
        )[0]["data"]
    )
    require(revived["trashed_at"] is None, "restore trash")
    ctx["parent"] = closed_parent
    ctx["leaf"] = revived


def tree_correctness(get, command, fail, ctx, cookie, csrf):
    tag = ctx["tag"]
    source = task_dto(command("POST", "/tasks", {"title": "Источник " + tag}, 201)[0]["data"])
    dest = task_dto(command("POST", "/tasks", {"title": "Приёмник " + tag}, 201)[0]["data"])
    child = task_dto(
        command(
            "POST",
            "/tasks",
            {
                "title": "Перенос членства " + tag,
                "parent_id": source["id"],
                "expected_parent_version": source["version"],
            },
            201,
        )[0]["data"]
    )
    source = task_dto(get("/tasks/" + source["id"]))
    require(source["version"] == 2, "create bumps source parent")
    fail(
        "PATCH",
        "/tasks/" + source["id"],
        409,
        "VERSION_CONFLICT",
        {"expected_version": 1, "patch": {"title": "Устарело " + tag}},
    )
    preview = preview_data(
        command(
            "POST",
            "/tasks/" + child["id"] + "/move/preview",
            {
                "expected_version": child["version"],
                "project_id": None,
                "section_id": None,
                "parent_id": dest["id"],
            },
        )[0]
    )
    command(
        "PATCH",
        "/tasks/" + dest["id"],
        {"expected_version": dest["version"], "patch": {"description_md": "До переноса"}},
    )
    fail(
        "POST",
        "/tasks/" + child["id"] + "/move",
        409,
        "VERSION_CONFLICT",
        {
            "expected_version": child["version"],
            "preview_token": preview["preview_token"],
            "confirm": True,
        },
    )
    dest = task_dto(get("/tasks/" + dest["id"]))
    source = task_dto(get("/tasks/" + source["id"]))
    child = task_dto(get("/tasks/" + child["id"]))
    ready = preview_data(
        command(
            "POST",
            "/tasks/" + child["id"] + "/move/preview",
            {
                "expected_version": child["version"],
                "project_id": None,
                "section_id": None,
                "parent_id": dest["id"],
            },
        )[0]
    )
    moved = task_dto(
        command(
            "POST",
            "/tasks/" + child["id"] + "/move",
            {
                "expected_version": child["version"],
                "preview_token": ready["preview_token"],
                "confirm": True,
            },
        )[0]["data"]
    )
    require(moved["parent_id"] == dest["id"], "moved under destination parent")
    source_after = task_dto(get("/tasks/" + source["id"]))
    dest_after = task_dto(get("/tasks/" + dest["id"]))
    require(source_after["version"] == source["version"] + 1, "move bumps old parent")
    require(dest_after["version"] == dest["version"] + 1, "move bumps new parent")
    fail(
        "PATCH",
        "/tasks/" + source["id"],
        409,
        "VERSION_CONFLICT",
        {"expected_version": source["version"], "patch": {"title": "Старый родитель " + tag}},
    )
    fail(
        "PATCH",
        "/tasks/" + dest["id"],
        409,
        "VERSION_CONFLICT",
        {"expected_version": dest["version"], "patch": {"title": "Новый родитель " + tag}},
    )

    project_parent = task_dto(
        command(
            "POST",
            "/tasks",
            {"title": "Проектный родитель " + tag, "project_id": ctx["project"]["id"]},
            201,
        )[0]["data"]
    )
    fail(
        "POST",
        "/tasks",
        422,
        "VALIDATION_ERROR",
        {
            "title": "Чужой проект " + tag,
            "parent_id": project_parent["id"],
            "expected_parent_version": project_parent["version"],
            "project_id": ctx["other"]["id"],
        },
    )
    nested = task_dto(
        command(
            "POST",
            "/tasks",
            {
                "title": "В проекте родителя " + tag,
                "parent_id": project_parent["id"],
                "expected_parent_version": task_dto(get("/tasks/" + project_parent["id"]))[
                    "version"
                ],
            },
            201,
        )[0]["data"]
    )
    require(nested["project_id"] == ctx["project"]["id"], "child inherits parent project")

    holder = task_dto(command("POST", "/tasks", {"title": "Держатель " + tag}, 201)[0]["data"])
    open_child = task_dto(
        command(
            "POST",
            "/tasks",
            {
                "title": "Открытый ребёнок " + tag,
                "parent_id": holder["id"],
                "expected_parent_version": holder["version"],
            },
            201,
        )[0]["data"]
    )
    holder = task_dto(get("/tasks/" + holder["id"]))
    grandchild = task_dto(
        command(
            "POST",
            "/tasks",
            {
                "title": "Открытый внук " + tag,
                "parent_id": open_child["id"],
                "expected_parent_version": open_child["version"],
            },
            201,
        )[0]["data"]
    )
    closed_child = task_dto(
        command(
            "POST",
            "/tasks/" + open_child["id"] + "/lifecycle",
            {
                "expected_version": task_dto(get("/tasks/" + open_child["id"]))["version"],
                "action": "complete",
                "active_children_policy": "complete_parent_only",
            },
        )[0]["data"]
    )
    require(closed_child["status"] == "done", "child completed with open grandchild")
    holder = task_dto(get("/tasks/" + holder["id"]))
    blocked = fail(
        "POST",
        "/tasks/" + holder["id"] + "/lifecycle",
        409,
        "DEPENDENTS_OPEN",
        {"expected_version": holder["version"], "action": "complete"},
    )
    details = blocked.get("error", {}).get("details")
    if isinstance(details, dict):
        require(grandchild["id"] in json.dumps(details), "open grandchild listed")
    require(task_dto(get("/tasks/" + holder["id"]))["status"] in OPEN_STATUSES, "holder stays open")

    archived_parent = task_dto(
        command("POST", "/tasks", {"title": "Архив родителя " + tag}, 201)[0]["data"]
    )
    archived_child = task_dto(
        command(
            "POST",
            "/tasks",
            {
                "title": "Архив ребёнка " + tag,
                "parent_id": archived_parent["id"],
                "expected_parent_version": archived_parent["version"],
            },
            201,
        )[0]["data"]
    )
    archived_parent = task_dto(get("/tasks/" + archived_parent["id"]))
    archived = task_dto(
        command(
            "POST",
            "/tasks/" + archived_parent["id"] + "/lifecycle",
            {"expected_version": archived_parent["version"], "action": "archive"},
        )[0]["data"]
    )
    require(archived["archived_at"], "parent archived")
    archived_child = task_dto(get("/tasks/" + archived_child["id"]))
    require(archived_child["archived_at"], "archive cascades to live child")
    active_named = page(get("/tasks?q=" + quote("Архив ребёнка " + tag) + "&limit=100"))
    require(
        archived_child["id"] not in ids_of(active_named),
        "archived child hidden from active list",
    )
    fail(
        "POST",
        "/tasks/" + archived_child["id"] + "/lifecycle",
        409,
        "INVALID_TRANSITION",
        {"expected_version": archived_child["version"], "action": "restore"},
    )
    restored_parent = task_dto(
        command(
            "POST",
            "/tasks/" + archived_parent["id"] + "/lifecycle",
            {"expected_version": archived["version"], "action": "restore"},
        )[0]["data"]
    )
    require(restored_parent["archived_at"] is None, "parent restored")
    require(
        task_dto(get("/tasks/" + archived_child["id"]))["archived_at"],
        "child stays archived until restored",
    )
    restored_child = task_dto(
        command(
            "POST",
            "/tasks/" + archived_child["id"] + "/lifecycle",
            {
                "expected_version": archived_child["version"],
                "action": "restore",
            },
        )[0]["data"]
    )
    require(restored_child["archived_at"] is None, "child restored under live parent")
    parent_after_restore = task_dto(get("/tasks/" + archived_parent["id"]))
    require(
        parent_after_restore["version"] == restored_parent["version"] + 1,
        "restore child bumps parent",
    )

    trash_parent = task_dto(
        command("POST", "/tasks", {"title": "Корзина родителя " + tag}, 201)[0]["data"]
    )
    trash_child = task_dto(
        command(
            "POST",
            "/tasks",
            {
                "title": "Корзина ребёнка " + tag,
                "parent_id": trash_parent["id"],
                "expected_parent_version": trash_parent["version"],
            },
            201,
        )[0]["data"]
    )
    trash_parent = task_dto(get("/tasks/" + trash_parent["id"]))
    trashed = task_dto(
        command(
            "POST",
            "/tasks/" + trash_parent["id"] + "/lifecycle",
            {"expected_version": trash_parent["version"], "action": "trash"},
        )[0]["data"]
    )
    require(trashed["trashed_at"], "parent trashed")
    trash_child = task_dto(get("/tasks/" + trash_child["id"]))
    require(trash_child["trashed_at"], "trash cascades to child")
    fail(
        "POST",
        "/tasks/" + trash_child["id"] + "/lifecycle",
        409,
        "INVALID_TRANSITION",
        {"expected_version": trash_child["version"], "action": "restore"},
    )
    command(
        "POST",
        "/tasks/" + trash_parent["id"] + "/lifecycle",
        {"expected_version": trashed["version"], "action": "restore"},
    )
    revived_child = task_dto(
        command(
            "POST",
            "/tasks/" + trash_child["id"] + "/lifecycle",
            {"expected_version": trash_child["version"], "action": "restore"},
        )[0]["data"]
    )
    require(revived_child["trashed_at"] is None, "trashed child restored after parent")

    racer = task_dto(command("POST", "/tasks", {"title": "Гонка родителя " + tag}, 201)[0]["data"])
    concurrent_parent(cookie, csrf, racer["id"], racer["version"], tag)


def concurrent_parent(cookie, csrf, parent_id, version, tag):
    results = [None, None]

    def worker(index, method, path, body):
        try:
            results[index] = raw_call(method, path, body, cookie, csrf)
        except Exception as error:
            results[index] = error

    threads = [
        threading.Thread(
            target=worker,
            args=(
                0,
                "POST",
                "/tasks",
                {
                    "title": "Гонка ребёнок " + tag,
                    "parent_id": parent_id,
                    "expected_parent_version": version,
                },
            ),
        ),
        threading.Thread(
            target=worker,
            args=(
                1,
                "PATCH",
                "/tasks/" + parent_id,
                {"expected_version": version, "patch": {"title": "Гонка родитель " + tag}},
            ),
        ),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    require(all(not isinstance(item, Exception) for item in results), f"parent race: {results}")
    created, patched = results
    winners = (created[0] == 201) + (patched[0] == 200)
    require(winners == 1, f"parent race statuses {[created[0], patched[0]]}")
    loser = patched if created[0] == 201 else created
    require(loser[0] == 409, "parent race loser status")
    require(loser[1].get("error", {}).get("code") == "VERSION_CONFLICT", "parent race conflict")


def counts_and_sections(get, command, fail, ctx):
    tag = ctx["tag"]
    project = get("/projects/" + ctx["project"]["id"])
    require(PROJECT_FIELDS <= set(project), "project reread")
    counts = project["task_counts"]
    require({"total", "done", "open"} <= set(counts), "task_counts")
    require(counts["total"] >= 1 and counts["done"] >= 1, "counts after tasks")
    require(
        counts["open"] == counts["total"] - counts["done"] or counts["open"] >= 1, "open counts"
    )

    section = command(
        "POST",
        "/projects/" + ctx["project"]["id"] + "/sections",
        {
            "expected_version": get("/projects/" + ctx["project"]["id"])["version"],
            "name": "Перенос " + tag,
        },
        201,
    )[0]["data"]
    placed = task_dto(
        command(
            "POST",
            "/tasks",
            {
                "title": "В разделе " + tag,
                "project_id": ctx["project"]["id"],
                "section_id": section["id"],
            },
            201,
        )[0]["data"]
    )
    fail(
        "DELETE",
        "/projects/" + ctx["project"]["id"] + "/sections/" + section["id"],
        409,
        "VERSION_CONFLICT",
        {
            "expected_version": section["version"],
            "move_tasks_to_section_id": ctx["dest"]["id"],
            "expected_task_versions": [],
        },
    )
    require(
        task_dto(get("/tasks/" + placed["id"]))["section_id"] == section["id"], "no partial move"
    )
    fail(
        "DELETE",
        "/projects/" + ctx["project"]["id"] + "/sections/" + section["id"],
        409,
        "VERSION_CONFLICT",
        {
            "expected_version": section["version"],
            "move_tasks_to_section_id": ctx["dest"]["id"],
            "expected_task_versions": [{"id": placed["id"], "version": placed["version"] + 5}],
        },
    )
    command(
        "DELETE",
        "/projects/" + ctx["project"]["id"] + "/sections/" + section["id"],
        {
            "expected_version": section["version"],
            "move_tasks_to_section_id": ctx["dest"]["id"],
            "expected_task_versions": [{"id": placed["id"], "version": placed["version"]}],
        },
    )
    moved = task_dto(get("/tasks/" + placed["id"]))
    require(moved["section_id"] == ctx["dest"]["id"], "section relocation")
    remaining = [
        item["id"] for item in page(get("/projects/" + ctx["project"]["id"] + "/sections"))["items"]
    ]
    require(section["id"] not in remaining, "archived section hidden")
    after = get("/projects/" + ctx["project"]["id"])["task_counts"]
    require(after["total"] >= counts["total"], "counts include relocated task")
    ctx["placed"] = moved


def grant(permission, scope_type, scope_id, effect="allow"):
    return {
        "permission": permission,
        "effect": effect,
        "scope": {"type": scope_type, "id": scope_id},
    }


def agent(send, get, name, role):
    created_agent = send("POST", "/agents", {"role": role, "name": name}, 201)[0]["data"]
    return get("/agents/" + created_agent["id"])


def set_grants(command, current, grants):
    return command(
        "PATCH",
        "/agents/" + current["id"],
        {"expected_version": current["version"], "patch": {"grants": grants}},
    )[0]["data"]


def internal(kind, actor_id, task_id=None, expected=200):
    payload = {
        "kind": kind,
        "actor_id": str(actor_id),
        "task_id": None if task_id is None else str(task_id),
    }
    result = json.loads(
        compose("exec", "-T", "core", "python", "-c", INTERNAL, stdin=json.dumps(payload))
    )
    require(result["status"] == expected, f"internal {kind}: {result}")
    return result.get("data")


def rights(send, get, command, fail, owner, ctx):
    tag = ctx["tag"]
    personal = task_dto(
        command("POST", "/tasks", {"title": "Личное закрытое " + tag}, 201)[0]["data"]
    )
    visible = task_dto(get("/tasks/" + ctx["placed"]["id"]))
    hidden = task_dto(
        command(
            "POST",
            "/tasks",
            {"title": "Закрытый проект " + tag, "project_id": ctx["other"]["id"]},
            201,
        )[0]["data"]
    )
    reader = agent(send, get, "Читатель задач " + tag, "viewer")
    writer = agent(send, get, "Исполнитель задач " + tag, "executor")
    fail(
        "PATCH",
        "/agents/" + reader["id"],
        422,
        "VALIDATION_ERROR",
        {
            "expected_version": reader["version"],
            "patch": {"grants": [grant("read_task", "task", str(uuid.uuid4()))]},
        },
    )
    reader = set_grants(
        command,
        reader,
        [
            grant("read_project", "project", ctx["project"]["id"]),
            grant("read_task", "project", ctx["project"]["id"]),
        ],
    )
    writer = set_grants(
        command,
        writer,
        [grant("read_task", "task", visible["id"])],
    )
    token = command(
        "POST",
        "/agents/" + reader["id"] + "/token",
        {"expected_version": reader["version"]},
    )[0]["data"]["secret"]
    call("GET", "/tasks/" + visible["id"], 401, bearer=token)
    call("GET", "/tasks", 401, bearer=token)
    call("GET", "/search?q=" + quote(tag), 401, bearer=token)

    seen = internal("read", reader["id"], visible["id"])
    require(
        seen["id"] == visible["id"] and seen["title"] == visible["title"],
        "reader sees project task",
    )
    internal("read", reader["id"], personal["id"], expected=404)
    internal("read", reader["id"], hidden["id"], expected=404)
    listed = internal("list", reader["id"])
    page(listed)
    listed_ids = {item["id"] for item in listed["items"]}
    require(
        personal["id"] not in listed_ids and hidden["id"] not in listed_ids,
        "reader list hides closed",
    )
    writer_seen = internal("read", writer["id"], visible["id"])
    require(writer_seen["id"] == visible["id"], "task grant")
    internal("read", writer["id"], personal["id"], expected=404)
    internal("read", owner, personal["id"])
    owner_list = internal("list", owner)
    page(owner_list)
    internal("read", str(uuid.uuid4()), visible["id"], expected=404)

    internal("read", reader["id"], visible["id"])
    reader = get("/agents/" + reader["id"])
    reader = set_grants(
        command,
        reader,
        [
            grant("read_task", "project", ctx["project"]["id"]),
            grant("read_task", "task", visible["id"], "deny"),
        ],
    )
    require(internal("cached", owner, visible["id"]), "task cache cold after deny")
    internal("read", reader["id"], visible["id"], expected=404)
    denied_list = internal("list", reader["id"])
    require(visible["id"] not in {item["id"] for item in denied_list["items"]}, "deny hides task")

    reader = get("/agents/" + reader["id"])
    reader = set_grants(command, reader, [grant("read_project", "project", ctx["project"]["id"])])
    internal("read", reader["id"], visible["id"], expected=404)

    reader = get("/agents/" + reader["id"])
    reader = set_grants(command, reader, [grant("read_task", "project", ctx["project"]["id"])])
    internal("read", reader["id"], visible["id"])
    command(
        "POST",
        "/agents/" + reader["id"] + "/access",
        {"expected_version": reader["version"], "state": "suspended"},
    )
    denied = json.loads(
        compose(
            "exec",
            "-T",
            "core",
            "python",
            "-c",
            INTERNAL,
            stdin=json.dumps({"kind": "read", "actor_id": reader["id"], "task_id": visible["id"]}),
        )
    )
    require(denied["status"] in (403, 404), "suspended reader closed")
    reader = get("/agents/" + reader["id"])
    command(
        "POST",
        "/agents/" + reader["id"] + "/access",
        {"expected_version": reader["version"], "state": "active"},
    )
    settings = get("/settings")
    command(
        "POST",
        "/agents/access",
        {"expected_version": settings["workspace_version"], "suspended": True},
    )
    paused = json.loads(
        compose(
            "exec",
            "-T",
            "core",
            "python",
            "-c",
            INTERNAL,
            stdin=json.dumps({"kind": "list", "actor_id": reader["id"], "task_id": None}),
        )
    )
    require(paused["status"] in (200, 403, 404), "global pause handled")
    if paused["status"] == 200:
        require(
            visible["id"] not in {item["id"] for item in paused["data"]["items"]},
            "global pause hides tasks",
        )
    else:
        require(paused["status"] in (403, 404), "global pause closes list")
    settings = get("/settings")
    command(
        "POST",
        "/agents/access",
        {"expected_version": settings["workspace_version"], "suspended": False},
    )
    internal("read", reader["id"], visible["id"])

    moved_personal = task_dto(get("/tasks/" + personal["id"]))
    preview = preview_data(
        command(
            "POST",
            "/tasks/" + personal["id"] + "/move/preview",
            {
                "expected_version": moved_personal["version"],
                "project_id": ctx["other"]["id"],
                "section_id": None,
                "parent_id": None,
            },
        )[0]
    )
    command(
        "POST",
        "/tasks/" + personal["id"] + "/move",
        {
            "expected_version": moved_personal["version"],
            "preview_token": preview["preview_token"],
            "confirm": True,
        },
    )
    internal("read", reader["id"], personal["id"], expected=404)

    reader = get("/agents/" + reader["id"])
    set_grants(command, reader, [])
    listed = internal("list", reader["id"])
    page(listed)
    require(visible["id"] not in {item["id"] for item in listed["items"]}, "revoked list")
    internal("read", reader["id"], visible["id"], expected=404)
    internal("read", writer["id"], visible["id"])
