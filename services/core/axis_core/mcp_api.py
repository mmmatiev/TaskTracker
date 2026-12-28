"""Private listener. Only a client of the dedicated MCP certificate authority reaches it."""

import os

from fastapi import APIRouter, HTTPException, Request

from fastapi.encoders import jsonable_encoder
from axis_core import (
    assignments,
    reservations,
    decisions,
    agent_write,
    agent_content,
    agent_read,
    agent_feed,
    agent_auth,
    calendar,
    db,
    projects,
    tool_schemas,
)

router = APIRouter()
HANDSHAKE = {"initialize", "notifications/initialized", "ping", "list_tools"}
WRITES = {
    "create_task",
    "update_task",
    "accept_task",
    "report_progress",
    "request_input",
    "submit_result",
}
ENABLED = frozenset(tool_schemas.TOOLS)


def credential(request, scheme):
    auth = request.headers.get("authorization", "")
    prefix = scheme + " "
    if not auth.startswith(prefix) or not auth[len(prefix) :]:
        raise HTTPException(401, "UNAUTHENTICATED")
    return auth[len(prefix) :]


def allowed_tools(actor, grants):
    tools = {
        "get_my_tasks",
        "get_task",
        "get_task_context",
        "search",
        "get_schedule",
        "find_free_time",
    }
    permissions = {g["permission"] for g in grants if g["effect"] == "allow"}
    if "read_project" in permissions:
        tools.add("get_project_context")
    if actor["role"] == "viewer":
        return sorted(tools & ENABLED)
    if "create_task" in permissions:
        tools.add("create_task")
    if "change_due" in permissions or "assign_task" in permissions:
        tools.add("update_task")
    if actor["role"] == "executor":
        tools.update(
            {"accept_task", "report_progress", "request_input", "submit_result", "update_task"}
        )
    return sorted(tools & ENABLED)


def enforce_quota(conn, actor, operation):
    # Count short-lived contexts across replicas. The current request is already inserted.
    uid = actor["id"]
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,2))", (str(uid),))
    counts = conn.execute(
        """SELECT count(*) AS total,
      count(*) FILTER(WHERE requested_operation=ANY(%s)) AS writes,
      count(*) FILTER(WHERE requested_operation='create_task') AS creates
      FROM mcp_auth_context WHERE user_id=%s AND expires_at>clock_timestamp()""",
        (list(WRITES), uid),
    ).fetchone()
    if (
        counts["total"] > 60
        or (operation in WRITES and counts["writes"] > 10)
        or (operation == "create_task" and counts["creates"] > 5)
    ):
        raise HTTPException(429, "RATE_LIMITED")


@router.post("/internal/v1/auth/agent-context")
def context(request: Request, body: dict):
    secret = credential(request, "Bearer")
    operation = body.get("requested_operation")
    if (
        set(body) != {"requested_operation"}
        or not isinstance(operation, str)
        or (operation not in HANDSHAKE and operation not in tool_schemas.TOOLS)
    ):
        raise HTTPException(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        raw, expiry, actor = agent_auth.issue(conn, secret, operation)
        if os.getenv("AXIS_PROFILE") == "daily":
            enforce_quota(conn, actor, operation)
        tools = allowed_tools(actor, projects.grants_for(conn, actor["id"]))
        data = {
            "context_id": raw,
            "expires_at": expiry,
            "effective_role": actor["role"],
            "allowed_tools": tools,
            "access_revision": actor["access_revision"],
        }
        if operation == "list_tools":
            data["tools"] = [tool_schemas.TOOLS[name] for name in tools]
        return data


@router.post("/internal/v1/commands/{operation}")
def command(operation: str, request: Request, body: dict):
    raw = credential(request, "Context")
    if operation not in ENABLED:
        raise HTTPException(404, "NOT_FOUND")
    if set(body) != {"arguments"}:
        raise HTTPException(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        actor, secret = agent_auth.resolve(conn, raw, operation, operation in WRITES)
        args = tool_schemas.validate(operation, body["arguments"])
        if os.getenv("AXIS_PROFILE") == "daily" and not any(
            conn.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,%s)) AS ok",
                (str(actor["id"]), slot),
            ).fetchone()["ok"]
            for slot in (3, 4)
        ):
            raise HTTPException(429, "RATE_LIMITED")
        return dispatch(conn, actor, request, operation, args, secret)


def dispatch(conn, actor, request, operation, args, secret):
    if operation in WRITES:
        if actor["role"] != "executor":
            raise HTTPException(403, "FORBIDDEN")
        if operation in {"create_task", "update_task"}:
            agent_write.authorize(conn, actor, operation, args)

            def execute():
                return agent_write.execute(conn, actor, operation, args)
        else:
            task = assignments.load_visible_task(conn, actor, args["task_id"])
            attempt = assignments.load_attempt(conn, actor["workspace_id"], args["attempt_id"])
            if (
                not attempt
                or attempt["agent_id"] != actor["id"]
                or attempt["task_id"] != task["id"]
                or not assignments.can_read_terms(conn, actor, task)
            ):
                raise HTTPException(404, "NOT_FOUND")

            if (
                operation == "request_input"
                and args["kind"] == "reschedule"
                and not reservations.can_see_reservation(conn, actor, task, attempt)
            ):
                raise HTTPException(403, "FORBIDDEN")

            def execute():
                body = {k: v for k, v in args.items() if k != "idempotency_key"}
                if operation in ("request_input", "submit_result"):
                    return decisions.transition(conn, actor, operation, body)
                return assignments.transition(conn, actor, operation, body)

        result = db.command(
            conn,
            actor["id"],
            request,
            args,
            execute,
            key=args["idempotency_key"],
            project_receipt=lambda data: agent_write.project_receipt(
                conn, actor, operation, args, data
            ),
        )
        return agent_content.compact(result, args)

    def fetch(page):
        if operation == "get_my_tasks":
            data = agent_feed.my_tasks(conn, actor, page, secret)
        elif operation in ("get_schedule", "find_free_time"):
            data = calendar.schedule(conn, actor, operation, page, secret)
        else:
            data = agent_read.read(conn, actor, operation, page, secret)
        return jsonable_encoder(data)

    return agent_content.read(operation, args, secret, fetch)
