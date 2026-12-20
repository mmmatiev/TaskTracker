"""Project workspace checks for an isolated rehearsal after access 3.1."""

import json
from datetime import datetime
import os
import uuid
from urllib.parse import quote

import access_sessions
from access import call
from smoke import compose, readiness, require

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
CONTEXT_FIELDS = {
    "project_id",
    "version",
    "author_id",
    "created_at",
    "content_md",
    "sources",
}
SECTION_FIELDS = {"id", "project_id", "name", "position", "version"}
PAGE_FIELDS = {"items", "next_cursor", "truncated", "as_of"}
REVISION_FIELDS = {"version", "author_id", "created_at"}
EMPTY_COUNTS = {"total": 0, "done": 0, "open": 0}

INTERNAL = r"""
import json, sys
from uuid import UUID
from fastapi import HTTPException
from axis_core.db import connection
from axis_core.projects import read_context, read_project, list_projects, list_sections, list_revisions

req = json.loads(sys.stdin.read())
actor = UUID(req["actor_id"])
project = UUID(req["project_id"])
try:
    with connection() as conn:
        if req["kind"] == "list":
            dto = [item["id"] for item in list_projects(conn, actor)["items"]]
        elif req["kind"] == "sections":
            dto = list_sections(conn, actor, project)["items"]
        elif req["kind"] == "revisions":
            dto = list_revisions(conn, actor, project)["items"]
        elif req["kind"] == "project":
            dto = read_project(conn, actor, project)
        else:
            dto = read_context(conn, actor, project, req.get("version"))
except HTTPException as error:
    print(json.dumps({"status": error.status_code}))
except Exception:
    print(json.dumps({"status": 503}))
else:
    print(json.dumps({"status": 200, "data": dto}, default=str))
"""

REDIS_KEYS = r"""
import sys
from axis_core.cache import _client, generation
project_id = sys.stdin.read().strip()
print(sum(1 for _ in _client().scan_iter(
    match=f"axis:v1:{generation()}:*:project:{project_id}:*")))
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
        if status < 400:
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

    call("GET", "/projects", 401)
    call("POST", "/projects", 401, body={"name": "Учёба"})
    call("POST", "/projects", 403, body={"name": "Учёба"}, cookie=cookie)
    catalog(send, get, command, fail, owner)
    study, thesis = workspace(send, get, command, fail, owner)
    rights(send, get, command, fail, owner, study, thesis, db)
    cache(send, get, command, fail, owner, study)
    print("Projects, sections, lifecycle, context, rights and cache OK")


def page(data):
    require(PAGE_FIELDS <= set(data), f"page fields missing: {data}")
    require(isinstance(data["items"], list), "page items")
    require(isinstance(data["truncated"], bool), "page truncated")
    return data


def project_dto(data, *, lifecycle=False):
    fields = PROJECT_FIELDS | ({"active_tasks"} if lifecycle else set())
    require(fields <= set(data), f"project fields missing: {data}")
    uuid.UUID(data["id"])
    require(data["status"] in ("active", "completed", "archived"), "project status")
    require(data["task_counts"] == EMPTY_COUNTS, "tasks are out of scope until 3.3")
    if lifecycle:
        require(data["active_tasks"] == [], "no tasks until 3.3")
    return data


def section_dto(data, project_id, *, created=False):
    fields = SECTION_FIELDS | ({"project_version"} if created else set())
    require(fields <= set(data), f"section fields missing: {data}")
    require(data["project_id"] == project_id, "section project_id")
    uuid.UUID(data["id"])
    return data


def context_dto(data, project_id, owner, *, written=False):
    fields = CONTEXT_FIELDS | ({"project_version"} if written else set())
    require(fields <= set(data), f"context fields missing: {data}")
    require(data["project_id"] == project_id, "context project_id")
    require(data["author_id"] == owner, "context author")
    require(isinstance(data["sources"], list), "context sources")
    return data


def created(headers, path):
    location = headers.get("location", "")
    require(location == path or location.endswith(path), f"Location {location!r} != {path}")


def catalog(send, get, command, fail, owner):
    fail("POST", "/projects", 422, "VALIDATION_ERROR", {"name": ""})
    fail("POST", "/projects", 422, "VALIDATION_ERROR", {"name": "Учёба", "owner_id": owner})
    fail("POST", "/projects", 422, "VALIDATION_ERROR", {"name": "Я" * 201})
    fail(
        "POST",
        "/projects",
        422,
        "VALIDATION_ERROR",
        {"name": "Учёба", "due": {"kind": "date", "date": "2026-12-31"}},
    )

    body = {
        "name": "Учёба",
        "goal": "Закрыть семестр",
        "description_md": "Рабочий проект семестра.",
        "due": {"kind": "date", "date": "2026-12-31", "timezone": "Europe/Moscow"},
    }
    key = str(uuid.uuid4())
    envelope, headers = command("POST", "/projects", body, 201, key)
    study = project_dto(envelope["data"])
    created(headers, "/api/v1/projects/" + study["id"])
    require(study["name"] == "Учёба" and study["status"] == "active", "created project")
    require(study["version"] == 1 and study["context_version"] == 1, "initial versions")
    require(study["due"] == body["due"], "date due")
    replay, replay_headers = command("POST", "/projects", body, 201, key)
    require(replay["data"] == study and replay["operation_id"] == envelope["operation_id"], "retry")
    created(replay_headers, "/api/v1/projects/" + study["id"])
    fail("POST", "/projects", 409, "IDEMPOTENCY_MISMATCH", dict(body, name="Другое"), key)

    thesis_body = {
        "name": "Диплом",
        "goal": "Защита",
        "due": {"kind": "datetime", "at": "2027-06-15T12:00:00+03:00"},
    }
    thesis = project_dto(command("POST", "/projects", thesis_body, 201)[0]["data"])
    require(
        thesis["due"]["kind"] == "datetime"
        and datetime.fromisoformat(thesis["due"]["at"])
        == datetime.fromisoformat(thesis_body["due"]["at"]),
        "datetime due",
    )

    listed = page(get("/projects"))
    ids = {item["id"] for item in listed["items"]}
    require({study["id"], thesis["id"]} <= ids, "list without status returns created projects")
    found = page(get("/projects?q=" + quote("Учёба")))
    require(any(item["id"] == study["id"] for item in found["items"]), "search by name")
    first = page(get("/projects?limit=1"))
    require(first["truncated"] and first["next_cursor"], "project page cursor")
    rest = page(get("/projects?cursor=" + first["next_cursor"]))
    require(rest["items"], "project page continuation")
    fail(
        "GET", "/projects?cursor=" + first["next_cursor"] + "&status=active", 422, "INVALID_CURSOR"
    )
    fail("GET", "/projects?limit=0", 422, "VALIDATION_ERROR")
    fail("GET", "/projects/" + str(uuid.uuid4()), 404, "NOT_FOUND")
    current = project_dto(get("/projects/" + study["id"]))
    require(current["id"] == study["id"] and "operation_id" not in current, "GET returns DTO")

    stale = {"expected_version": 1, "patch": {"name": "Учёба 2"}}
    patched = project_dto(command("PATCH", "/projects/" + study["id"], stale)[0]["data"])
    require(patched["name"] == "Учёба 2" and patched["version"] == 2, "rename")
    fail("PATCH", "/projects/" + study["id"], 409, "VERSION_CONFLICT", stale)
    cleared = project_dto(
        command(
            "PATCH",
            "/projects/" + study["id"],
            {"expected_version": 2, "patch": {"due": None, "goal": "Семестр и защита"}},
        )[0]["data"]
    )
    require(cleared["due"] is None and cleared["version"] == 3, "clear due")
    reread = project_dto(get("/projects/" + study["id"]))
    require(reread["name"] == "Учёба 2" and reread["goal"] == "Семестр и защита", "reread")
    return study, thesis


def workspace(send, get, command, fail, owner):
    listed = page(get("/projects?q=" + quote("Учёба")))
    study = project_dto(next(item for item in listed["items"] if item["name"] == "Учёба 2"))
    thesis = project_dto(
        next(item for item in page(get("/projects?q=" + quote("Диплом")))["items"])
    )
    sections(send, get, command, fail, study)
    study = project_dto(get("/projects/" + study["id"]))
    lifecycle(get, command, fail, study, thesis)
    study = project_dto(get("/projects/" + study["id"]))
    thesis = project_dto(get("/projects/" + thesis["id"]))
    context(get, command, fail, owner, study)
    return project_dto(get("/projects/" + study["id"])), project_dto(
        get("/projects/" + thesis["id"])
    )


def sections(send, get, command, fail, study):
    path = "/projects/" + study["id"] + "/sections"
    version = study["version"]
    first_env, first_headers = command(
        "POST", path, {"expected_version": version, "name": "Архитектура ВС"}, 201
    )
    first = section_dto(first_env["data"], study["id"], created=True)
    created(first_headers, "/api/v1" + path + "/" + first["id"])
    require(first["project_version"] == version + 1, "section create bumps project")
    second = section_dto(
        command(
            "POST",
            path,
            {"expected_version": first["project_version"], "name": "Диплом", "position": 2},
            201,
        )[0]["data"],
        study["id"],
        created=True,
    )
    listed = page(get(path))
    names = [item["name"] for item in listed["items"]]
    require(
        names == ["Архитектура ВС", "Диплом"] or set(names) == {"Архитектура ВС", "Диплом"}, names
    )
    page(get(path + "?limit=1"))
    renamed = section_dto(
        command(
            "PATCH",
            path + "/" + first["id"],
            {"expected_version": first["version"], "patch": {"name": "Архитектура"}},
        )[0]["data"],
        study["id"],
    )
    require(
        renamed["name"] == "Архитектура" and renamed["version"] == first["version"] + 1, "rename"
    )
    fail(
        "PATCH",
        path + "/" + first["id"],
        409,
        "VERSION_CONFLICT",
        {"expected_version": first["version"], "patch": {"name": "Старое"}},
    )
    swap = {
        "expected_version": second["version"],
        "patch": {"position": renamed["position"]},
        "swap_with": {"id": first["id"], "expected_version": first["version"]},
    }
    fail("PATCH", path + "/" + second["id"], 409, "VERSION_CONFLICT", swap)
    require(
        page(get(path))["items"] == [renamed, {k: second[k] for k in SECTION_FIELDS}],
        "no partial reorder",
    )
    swap["swap_with"]["expected_version"] = renamed["version"]
    receipt, _ = command("PATCH", path + "/" + second["id"], swap)
    require(
        {item["id"] for item in receipt["versions"]} == {first["id"], second["id"]}, "swap versions"
    )
    second, renamed = page(get(path))["items"]
    require(second["name"] == "Диплом" and renamed["position"] == 2, "atomic swap")
    moved = section_dto(
        command(
            "PATCH",
            path + "/" + second["id"],
            {"expected_version": second["version"], "patch": {"position": 0}},
        )[0]["data"],
        study["id"],
    )
    require(moved["position"] == 0, "section order")
    ordered = [item["id"] for item in page(get(path))["items"]]
    require(ordered[0] == second["id"], "stable section order")
    command(
        "DELETE",
        path + "/" + first["id"],
        {
            "expected_version": renamed["version"],
            "move_tasks_to_section_id": None,
            "expected_task_versions": [],
        },
    )
    remaining = [item["id"] for item in page(get(path))["items"]]
    require(first["id"] not in remaining and second["id"] in remaining, "archived section hidden")
    fail(
        "POST",
        path,
        409,
        "VERSION_CONFLICT",
        {"expected_version": version, "name": "Поздний раздел"},
    )


def lifecycle(get, command, fail, study, thesis):
    complete = project_dto(
        command(
            "POST",
            "/projects/" + thesis["id"] + "/lifecycle",
            {"expected_version": thesis["version"], "action": "complete"},
        )[0]["data"],
        lifecycle=True,
    )
    require(complete["status"] == "completed", "complete")
    fail(
        "POST",
        "/projects/" + thesis["id"] + "/lifecycle",
        409,
        "VERSION_CONFLICT",
        {"expected_version": thesis["version"], "action": "archive"},
    )
    archived_done = project_dto(
        command(
            "POST",
            "/projects/" + thesis["id"] + "/lifecycle",
            {"expected_version": complete["version"], "action": "archive"},
        )[0]["data"],
        lifecycle=True,
    )
    require(archived_done["status"] == "archived", "archive completed")
    restored_done = project_dto(
        command(
            "POST",
            "/projects/" + thesis["id"] + "/lifecycle",
            {"expected_version": archived_done["version"], "action": "restore"},
        )[0]["data"],
        lifecycle=True,
    )
    require(restored_done["status"] == "completed", "restore completed")
    reopened = project_dto(
        command(
            "POST",
            "/projects/" + thesis["id"] + "/lifecycle",
            {"expected_version": restored_done["version"], "action": "reopen"},
        )[0]["data"],
        lifecycle=True,
    )
    require(reopened["status"] == "active", "reopen")

    archived = project_dto(
        command(
            "POST",
            "/projects/" + study["id"] + "/lifecycle",
            {"expected_version": study["version"], "action": "archive"},
        )[0]["data"],
        lifecycle=True,
    )
    require(archived["status"] == "archived", "archive active")
    fail(
        "POST",
        "/projects/" + study["id"] + "/lifecycle",
        409,
        "INVALID_TRANSITION",
        {"expected_version": archived["version"], "action": "complete"},
    )
    all_statuses = {item["id"]: item["status"] for item in page(get("/projects"))["items"]}
    require(all_statuses.get(study["id"]) == "archived", "default list includes archived")
    active_ids = {item["id"] for item in page(get("/projects?status=active"))["items"]}
    require(study["id"] not in active_ids, "status filter")
    restored = project_dto(
        command(
            "POST",
            "/projects/" + study["id"] + "/lifecycle",
            {"expected_version": archived["version"], "action": "restore"},
        )[0]["data"],
        lifecycle=True,
    )
    require(restored["status"] == "active", "restore prior active state")
    sections = page(get("/projects/" + study["id"] + "/sections"))
    require(any(item["name"] == "Диплом" for item in sections["items"]), "sections survive restore")
    context = get("/projects/" + study["id"] + "/context")
    require(context["project_id"] == study["id"], "context survives restore")


def context(get, command, fail, owner, study):
    path = "/projects/" + study["id"] + "/context"
    initial = context_dto(get(path), study["id"], owner)
    require(
        initial["version"] == 1 and initial["content_md"] == "" and initial["sources"] == [],
        "empty revision 1",
    )
    revisions = page(get(path + "/revisions"))
    require(
        revisions["items"] and REVISION_FIELDS <= set(revisions["items"][0]), "revision metadata"
    )
    require("content_md" not in revisions["items"][0], "revisions omit text")

    first_text = "Цели семестра и ссылка на методичку."
    sources = [{"url": "https://example.edu/methodichka", "label": "Методичка"}]
    key = str(uuid.uuid4())
    saved, _ = command(
        "PUT",
        path,
        {"expected_version": study["version"], "content_md": first_text, "sources": sources},
        200,
        key,
    )
    second = context_dto(saved["data"], study["id"], owner, written=True)
    require(second["version"] == 2 and second["content_md"] == first_text, "revision 2")
    require(second["project_version"] == study["version"] + 1, "context bumps project")
    require(second["sources"][0]["url"] == sources[0]["url"], "source url")
    require(second["sources"][0]["source_kind"] == "external_link", "external source")
    replay, _ = command(
        "PUT",
        path,
        {"expected_version": study["version"], "content_md": first_text, "sources": sources},
        200,
        key,
    )
    require(
        replay["data"]["version"] == 2 and replay["operation_id"] == saved["operation_id"],
        "context retry",
    )
    fail(
        "PUT",
        path,
        409,
        "IDEMPOTENCY_MISMATCH",
        {"expected_version": study["version"], "content_md": "Другой текст", "sources": sources},
        key,
    )
    fail(
        "PUT",
        path,
        409,
        "VERSION_CONFLICT",
        {"expected_version": study["version"], "content_md": "Вкладка 2"},
    )
    current = project_dto(get("/projects/" + study["id"]))
    third_text = "Обновлённые инструкции после консультации."
    third = context_dto(
        command(
            "PUT",
            path,
            {"expected_version": current["version"], "content_md": third_text, "sources": sources},
        )[0]["data"],
        study["id"],
        owner,
        written=True,
    )
    require(third["version"] == 3 and third["content_md"] == third_text, "revision 3")
    old = context_dto(get(path + "?version=1"), study["id"], owner)
    require(old["content_md"] == "" and old["version"] == 1, "old empty revision")
    kept = context_dto(get(path + "?version=2"), study["id"], owner)
    require(kept["content_md"] == first_text and kept["author_id"] == owner, "old text preserved")
    require(context_dto(get(path), study["id"], owner)["version"] == 3, "current revision")
    fail("GET", path + "?version=4", 404, "NOT_FOUND")
    history = page(get(path + "/revisions?limit=1"))
    require(history["truncated"] and history["next_cursor"], "revision pages")
    later = page(get(path + "/revisions?cursor=" + history["next_cursor"]))
    versions = [item["version"] for item in history["items"] + later["items"]]
    require(set(versions) >= {1, 2, 3}, "revision numbers")
    fail(
        "PUT",
        path,
        422,
        "VALIDATION_ERROR",
        {"expected_version": third["project_version"], "content_md": "x" * (64 * 1024 + 1)},
    )


def grant(permission, project_id, effect="allow"):
    return {
        "permission": permission,
        "effect": effect,
        "scope": {"type": "project", "id": project_id},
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


def internal(kind, actor_id, project_id, version=None, expected=200):
    payload = {
        "kind": kind,
        "actor_id": str(actor_id),
        "project_id": str(project_id),
        "version": version,
    }
    result = json.loads(
        compose("exec", "-T", "core", "python", "-c", INTERNAL, stdin=json.dumps(payload))
    )
    require(result["status"] == expected, f"internal {kind}: {result}")
    return result.get("data")


def rights(send, get, command, fail, owner, study, thesis, db):
    reader = agent(send, get, "Читатель учёбы", "viewer")
    writer = agent(send, get, "Исполнитель диплома", "executor")
    fail(
        "PATCH",
        "/agents/" + reader["id"],
        422,
        "VALIDATION_ERROR",
        {
            "expected_version": reader["version"],
            "patch": {"grants": [grant("read_project", str(uuid.uuid4()))]},
        },
    )
    fail(
        "PATCH",
        "/agents/" + reader["id"],
        422,
        "VALIDATION_ERROR",
        {
            "expected_version": reader["version"],
            "patch": {
                "grants": [
                    {
                        "permission": "read_project",
                        "effect": "allow",
                        "scope": {"type": "workspace", "id": study["id"]},
                    }
                ]
            },
        },
    )
    fail(
        "PATCH",
        "/agents/" + reader["id"],
        422,
        "VALIDATION_ERROR",
        {
            "expected_version": reader["version"],
            "patch": {
                "grants": [
                    {
                        "permission": "read_task",
                        "effect": "allow",
                        "scope": {"type": "task", "id": str(uuid.uuid4())},
                    }
                ]
            },
        },
    )
    reader = set_grants(command, reader, [grant("read_project", study["id"])])
    writer = set_grants(
        command,
        writer,
        [grant("read_project", thesis["id"]), grant("read_task", study["id"])],
    )
    token = command(
        "POST",
        "/agents/" + reader["id"] + "/token",
        {"expected_version": reader["version"]},
    )[0]["data"]["secret"]
    call("GET", "/projects/" + study["id"], 401, bearer=token)
    call("GET", "/projects", 401, bearer=token)

    require(internal("list", reader["id"], study["id"]) == [study["id"]], "reader list")
    require(internal("list", writer["id"], thesis["id"]) == [thesis["id"]], "writer list")
    require(len(internal("sections", reader["id"], study["id"])) == 1, "reader sections")
    require(len(internal("revisions", reader["id"], study["id"])) == 3, "reader history")
    seen = internal("project", reader["id"], study["id"])
    require(seen["id"] == study["id"] and seen["name"] == study["name"], "reader sees study")
    internal("context", reader["id"], study["id"])
    internal("context", reader["id"], study["id"], 1)
    internal("project", reader["id"], thesis["id"], expected=404)
    internal("context", reader["id"], thesis["id"], expected=404)
    internal("project", writer["id"], thesis["id"])
    internal("context", writer["id"], thesis["id"])
    internal("project", writer["id"], study["id"], expected=404)
    internal("project", owner, study["id"])
    internal("context", owner, study["id"], 2)
    internal("project", str(uuid.uuid4()), study["id"], expected=404)

    reader = get("/agents/" + reader["id"])
    deny = grant("read_project", study["id"], "deny")
    fail(
        "PATCH",
        "/agents/" + reader["id"],
        422,
        "VALIDATION_ERROR",
        {
            "expected_version": reader["version"],
            "patch": {"grants": [grant("read_project", study["id"]), deny]},
        },
    )
    reader = set_grants(command, reader, [deny])
    internal("project", reader["id"], study["id"], expected=404)
    internal("context", reader["id"], study["id"], 1, expected=404)

    reader = get("/agents/" + reader["id"])
    reader = set_grants(command, reader, [grant("read_project", study["id"])])
    internal("project", reader["id"], study["id"])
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
            stdin=json.dumps(
                {
                    "kind": "project",
                    "actor_id": reader["id"],
                    "project_id": study["id"],
                    "version": None,
                }
            ),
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
            stdin=json.dumps(
                {
                    "kind": "context",
                    "actor_id": reader["id"],
                    "project_id": study["id"],
                    "version": 2,
                }
            ),
        )
    )
    require(paused["status"] in (403, 404), "global pause closes context")
    settings = get("/settings")
    command(
        "POST",
        "/agents/access",
        {"expected_version": settings["workspace_version"], "suspended": False},
    )
    internal("context", reader["id"], study["id"], 2)

    reader = get("/agents/" + reader["id"])
    set_grants(command, reader, [])
    require(internal("list", reader["id"], study["id"]) == [], "revoked list")
    internal("sections", reader["id"], study["id"], expected=404)
    internal("revisions", reader["id"], study["id"], expected=404)
    internal("project", reader["id"], study["id"], expected=404)
    internal("context", reader["id"], study["id"], expected=404)
    internal("context", reader["id"], study["id"], 1, expected=404)
    internal("project", writer["id"], thesis["id"])
    require(
        db("SELECT count(*) FROM command_receipt WHERE result->'data' ? 'secret'") == "0",
        "token secret stored",
    )


def redis_hits(project_id):
    return int(
        compose("exec", "-T", "core", "python", "-c", REDIS_KEYS, stdin=str(project_id)).strip()
    )


def cache(send, get, command, fail, owner, study):
    project_dto(get("/projects/" + study["id"]))
    context_dto(get("/projects/" + study["id"] + "/context"), study["id"], owner)
    require(redis_hits(study["id"]) > 0, "project or context was not cached")
    current = project_dto(get("/projects/" + study["id"]))
    renamed = project_dto(
        command(
            "PATCH",
            "/projects/" + study["id"],
            {"expected_version": current["version"], "patch": {"name": "Учёба после правки"}},
        )[0]["data"]
    )
    reread = project_dto(get("/projects/" + study["id"]))
    require(
        reread["name"] == renamed["name"] and reread["version"] == renamed["version"],
        "cache refresh",
    )

    reader = None
    for item in page(get("/agents?limit=100"))["items"]:
        if item["name"] == "Читатель учёбы":
            reader = item
            break
    require(reader is not None, "reader account missing")
    reader = set_grants(command, reader, [grant("read_project", study["id"])])
    internal("project", reader["id"], study["id"])
    require(redis_hits(study["id"]) > 0, "cache stayed warm")
    set_grants(command, get("/agents/" + reader["id"]), [])
    internal("project", reader["id"], study["id"], expected=404)
    internal("context", reader["id"], study["id"], 1, expected=404)

    try:
        compose("stop", "redis")
        readiness(failed="redis")
        fallback = project_dto(get("/projects/" + study["id"]))
        require(fallback["name"] == "Учёба после правки", "read from database without redis")
        context_dto(get("/projects/" + study["id"] + "/context?version=2"), study["id"], owner)
    finally:
        compose("start", "redis")
        readiness()

    project_dto(get("/projects/" + study["id"]))
    try:
        compose("stop", "postgres")
        readiness(failed="postgres")
        send("GET", "/projects/" + study["id"], status=503)
        failed = json.loads(
            compose(
                "exec",
                "-T",
                "core",
                "python",
                "-c",
                INTERNAL,
                stdin=json.dumps(
                    {
                        "kind": "project",
                        "actor_id": owner,
                        "project_id": study["id"],
                        "version": None,
                    }
                ),
            )
        )
        require(failed["status"] != 200, "cache must not serve data while database is down")
    finally:
        compose("start", "postgres")
        readiness()
    restored = project_dto(get("/projects/" + study["id"]))
    require(restored["name"] == "Учёба после правки", "project readable after database restore")
