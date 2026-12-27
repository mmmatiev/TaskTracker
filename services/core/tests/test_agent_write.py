import sys
import types
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from axis_core.agent_write import authorize, execute

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
WID = uuid4()
OWNER = uuid4()
AGENT = uuid4()
OTHER = uuid4()
PROJECT = uuid4()
TASK = uuid4()
ATTEMPT = uuid4()
ITEM = uuid4()
KEY = str(uuid4())


class Result:
    def __init__(self, row=None, rows=None):
        self.row = row
        self.rows = [] if rows is None and row is None else (rows if rows is not None else [row])

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


def actor(**kw):
    data = {
        "id": AGENT,
        "workspace_id": WID,
        "role": "executor",
        "owner_id": OWNER,
        "agents_suspended": False,
        "state": "active",
    }
    data.update(kw)
    return data


def grant(permission, kind, scope_id, effect="allow"):
    row = {
        "permission": permission,
        "effect": effect,
        "scope_kind": kind,
        "workspace_id": WID,
        "project_id": None,
        "task_id": None,
        "participant_id": None,
    }
    row[kind + "_id" if kind != "workspace" else "workspace_id"] = scope_id
    return row


def task_row(**kw):
    row = {
        "id": TASK,
        "workspace_id": WID,
        "title": "Обзор",
        "description_md": None,
        "status": "planned",
        "priority": 3,
        "project_id": PROJECT,
        "section_id": None,
        "parent_id": None,
        "assignee_id": AGENT,
        "plan_date": None,
        "due_date": None,
        "due_at": None,
        "due_timezone": None,
        "available_from_date": None,
        "available_from_at": None,
        "available_from_timezone": None,
        "version": 3,
        "created_by": OWNER,
        "created_at": NOW,
        "updated_at": NOW,
        "archived_at": None,
        "deleted_at": None,
        "blocked_reason": None,
        "completed_at": None,
        "series_id": None,
        "series_local_date": None,
    }
    row.update(kw)
    return row


class Conn:
    def __init__(self, **kw):
        self.task = kw.get("task", task_row())
        self.grants = kw.get("grants", [])
        self.attempt = kw.get("attempt")
        self.live_attempt = kw.get("live_attempt")
        self.assignment = kw.get("assignment")
        self.project = kw.get("project", {"id": PROJECT, "status": "active"})
        self.item = kw.get("item")
        self.comment = None
        self.created = None
        self.position = 0

    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        if text.startswith("SELECT * FROM access_grant"):
            return Result(rows=self.grants)
        if "FROM project WHERE" in text:
            return Result(self.project)
        if "FROM assignment WHERE" in text:
            return Result(self.assignment)
        if "FROM attempt WHERE" in text and "ended_at IS NULL" in text:
            return Result(self.live_attempt)
        if "FROM attempt WHERE" in text:
            return Result(self.attempt)
        if "FROM checklist_item WHERE" in text:
            return Result(self.item)
        if "FROM task_comment WHERE" in text:
            return Result(self.comment)
        if "FROM task_link WHERE" in text:
            return Result(rows=[])
        if "count(*) AS total" in text:
            return Result({"done": 0, "total": 0})
        if "max(sort_order)" in text:
            return Result({"n": 0})
        if text.startswith("INSERT INTO task("):
            self.created = task_row(
                id=params[0],
                title=params[2],
                description_md=params[3],
                priority=params[4],
                project_id=params[5],
                section_id=params[6],
                parent_id=params[7],
                assignee_id=params[8],
                created_by=params[17],
                version=1,
            )
            self.task = self.created
            return Result()
        if text.startswith("INSERT INTO task_comment"):
            self.comment = {
                "id": params[0],
                "task_id": params[2],
                "author_id": params[3],
                "created_at": NOW,
                "body_md": params[4],
                "links": params[5].obj if hasattr(params[5], "obj") else params[5],
            }
            return Result()
        if text.startswith("UPDATE task SET"):
            self.task = dict(self.task)
            self.task["version"] += 1
            self.task["updated_at"] = NOW
            if "due_date=%s" in text:
                self.task["due_date"] = params[0]
                self.task["due_at"] = params[1]
                self.task["due_timezone"] = params[2]
            return Result(self.task)
        if text.startswith("UPDATE checklist_item SET"):
            self.item = dict(self.item)
            self.item["checked"] = params[0]
            self.item["checked_by"] = params[1]
            self.item["checked_at"] = params[2]
            return Result()
        if "FROM task WHERE id=%s" in text:
            return Result(self.created or self.task)
        if "FROM task WHERE workspace_id=%s AND id=%s" in text:
            wanted = params[1]
            row = self.task if self.task and self.task["id"] == wanted else None
            return Result(row)
        if "UPDATE workspace SET change_position" in text:
            self.position += 1
            return Result({"id": WID, "change_position": self.position})
        return Result()


def card_grants(*extra):
    return [
        grant("read_task", "project", PROJECT),
        *[grant(name, "project", PROJECT) for name in extra],
    ]


class AgentWriteValidationTests(unittest.TestCase):
    def invalid(self, fn, *args):
        with self.assertRaises(HTTPException) as error:
            fn(*args)
        self.assertEqual(error.exception.status_code, 422)

    def test_mixed_patch_and_forbidden_fields_rejected(self):
        conn = Conn(grants=card_grants("change_due"))
        base = {
            "task_id": str(TASK),
            "expected_version": 3,
            "idempotency_key": KEY,
            "action": "patch",
        }
        self.invalid(
            authorize,
            conn,
            actor(),
            "update_task",
            dict(base, patch={"due": None, "title": "x"}),
        )
        self.invalid(
            authorize,
            conn,
            actor(),
            "update_task",
            dict(base, patch={"due": None, "assignee_id": str(AGENT)}),
        )
        self.invalid(authorize, conn, actor(), "update_task", dict(base, patch={"title": "x"}))

    def test_comment_requires_attempt_and_checklist_bool(self):
        conn = Conn(grants=card_grants(), attempt={"id": ATTEMPT, "task_id": TASK})
        self.invalid(
            authorize,
            conn,
            actor(),
            "update_task",
            {
                "task_id": str(TASK),
                "expected_version": 3,
                "action": "comment",
                "body_md": "Готово",
            },
        )
        self.invalid(
            authorize,
            conn,
            actor(),
            "update_task",
            {
                "task_id": str(TASK),
                "expected_version": 3,
                "action": "checklist",
                "item_id": str(ITEM),
                "checked": "yes",
                "attempt_id": str(ATTEMPT),
            },
        )

    def test_suspended_actor_rejected_before_write(self):
        with self.assertRaises(HTTPException) as error:
            authorize(Conn(), actor(agents_suspended=True), "create_task", {"title": "Личное"})
        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(error.exception.detail, "ACCOUNT_SUSPENDED")


class AgentWriteAuthorizeTests(unittest.TestCase):
    def test_replay_does_not_recheck_version(self):
        conn = Conn(task=task_row(version=9), grants=card_grants("change_due"))
        args = {
            "task_id": str(TASK),
            "expected_version": 3,
            "idempotency_key": KEY,
            "action": "patch",
            "patch": {"due": None},
        }
        self.assertEqual(authorize(conn, actor(), "update_task", args)["expected_version"], 3)

    def test_replay_hides_task_after_deny(self):
        conn = Conn(
            grants=[
                grant("read_task", "project", PROJECT),
                grant("read_task", "task", TASK, "deny"),
                grant("change_due", "project", PROJECT),
            ]
        )
        with self.assertRaises(HTTPException) as error:
            authorize(
                conn,
                actor(),
                "update_task",
                {
                    "task_id": str(TASK),
                    "expected_version": 3,
                    "action": "patch",
                    "patch": {"due": None},
                },
            )
        self.assertEqual(error.exception.status_code, 404)

    def test_workspace_create_cannot_open_project(self):
        conn = Conn(grants=[grant("create_task", "workspace", WID)])
        authorize(conn, actor(), "create_task", {"title": "Личное", "idempotency_key": KEY})
        with self.assertRaises(HTTPException) as error:
            authorize(
                conn,
                actor(),
                "create_task",
                {"title": "В проекте", "project_id": str(PROJECT), "idempotency_key": KEY},
            )
        self.assertEqual(error.exception.status_code, 404)

    def test_terms_only_replay_cannot_read_due_change_receipt(self):
        conn = Conn(grants=[grant("read_terms", "task", TASK)])
        args = {
            "task_id": str(TASK),
            "expected_version": 1,
            "action": "patch",
            "patch": {"due": None},
        }
        with self.assertRaises(HTTPException) as error:
            authorize(conn, actor(), "update_task", args)
        self.assertEqual(error.exception.status_code, 404)


class AgentWriteExecuteTests(unittest.TestCase):
    def test_patch_requires_change_due_and_updates_due(self):
        args = {
            "task_id": str(TASK),
            "expected_version": 3,
            "idempotency_key": KEY,
            "action": "patch",
            "patch": {"due": {"kind": "date", "date": "2026-12-27", "timezone": "UTC"}},
        }
        with self.assertRaises(HTTPException) as error:
            execute(Conn(grants=card_grants()), actor(), "update_task", args)
        self.assertEqual(error.exception.status_code, 403)
        result = execute(Conn(grants=card_grants("change_due")), actor(), "update_task", args)
        self.assertEqual(result["due"]["date"], "2026-12-27")
        self.assertEqual(result["version"], 4)
        self.assertIsNone(result["plan_interval"])

    def test_stale_version_conflicts_on_execute(self):
        with self.assertRaises(HTTPException) as error:
            execute(
                Conn(task=task_row(version=4), grants=card_grants("change_due")),
                actor(),
                "update_task",
                {
                    "task_id": str(TASK),
                    "expected_version": 3,
                    "action": "patch",
                    "patch": {"due": None},
                },
            )
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(error.exception.detail, "VERSION_CONFLICT")

    def test_comment_rejects_closed_attempt(self):
        conn = Conn(
            grants=card_grants(),
            attempt={
                "id": ATTEMPT,
                "task_id": TASK,
                "agent_id": AGENT,
                "ended_at": NOW,
            },
        )
        with self.assertRaises(HTTPException) as error:
            execute(
                conn,
                actor(),
                "update_task",
                {
                    "task_id": str(TASK),
                    "expected_version": 3,
                    "action": "comment",
                    "attempt_id": str(ATTEMPT),
                    "body_md": "Комментарий",
                },
            )
        self.assertEqual(error.exception.detail, "ATTEMPT_CLOSED")

    def test_comment_writes_for_live_executor_attempt(self):
        conn = Conn(
            grants=card_grants(),
            attempt={
                "id": ATTEMPT,
                "task_id": TASK,
                "agent_id": AGENT,
                "ended_at": None,
            },
        )
        result = execute(
            conn,
            actor(),
            "update_task",
            {
                "task_id": str(TASK),
                "expected_version": 3,
                "action": "comment",
                "attempt_id": str(ATTEMPT),
                "body_md": "Комментарий",
            },
        )
        self.assertEqual(result["body_md"], "Комментарий")
        self.assertEqual(result["author_id"], str(AGENT))
        self.assertEqual(result["task_version"], 4)

    def test_checklist_marks_existing_item(self):
        conn = Conn(
            grants=card_grants(),
            attempt={
                "id": ATTEMPT,
                "task_id": TASK,
                "agent_id": AGENT,
                "ended_at": None,
            },
            item={
                "id": ITEM,
                "task_id": TASK,
                "title": "Сверить источники",
                "checked": False,
                "sort_order": 1,
                "checked_by": None,
                "checked_at": None,
            },
        )
        result = execute(
            conn,
            actor(),
            "update_task",
            {
                "task_id": str(TASK),
                "expected_version": 3,
                "action": "checklist",
                "attempt_id": str(ATTEMPT),
                "item_id": str(ITEM),
                "checked": True,
            },
        )
        self.assertTrue(result["checked"])
        self.assertEqual(result["checked_by"], str(AGENT))
        self.assertEqual(result["task_version"], 4)

    def test_assign_refuses_live_attempt_and_calls_assign(self):
        args = {
            "task_id": str(TASK),
            "expected_version": 3,
            "action": "assign",
            "agent_id": str(OTHER),
            "terms": {
                "expected_result_md": "Обзор источников",
                "acceptance_criteria": ["Список сверен"],
                "restrictions_md": "",
                "materials": [],
            },
        }
        live = Conn(
            grants=card_grants("assign_task"),
            live_attempt={"id": ATTEMPT},
        )
        with self.assertRaises(HTTPException) as error:
            execute(live, actor(), "update_task", args)
        self.assertEqual(error.exception.detail, "INVALID_TRANSITION")

        called = {}

        def fake_assign(conn, actor_row, task_id, body):
            called["task_id"] = task_id
            called["body"] = body
            return {
                "task": {"id": str(TASK), "version": 4, "status": "planned", "due": None},
                "attempt": {"id": str(ATTEMPT)},
                "decision": None,
                "result": None,
            }

        module = types.ModuleType("axis_core.assignments")
        module.assign = fake_assign
        previous = sys.modules.get("axis_core.assignments")
        sys.modules["axis_core.assignments"] = module
        try:
            result = execute(Conn(grants=card_grants("assign_task")), actor(), "update_task", args)
        finally:
            if previous is None:
                sys.modules.pop("axis_core.assignments", None)
            else:
                sys.modules["axis_core.assignments"] = previous
        self.assertEqual(called["task_id"], TASK)
        self.assertEqual(called["body"]["agent_id"], str(OTHER))
        self.assertIn("terms", called["body"])
        self.assertEqual(result["attempt"]["id"], str(ATTEMPT))

    def test_create_personal_task_sets_creator_assignee(self):
        conn = Conn(grants=[grant("create_task", "workspace", WID)])
        result = execute(
            conn,
            actor(),
            "create_task",
            {"title": "Личное", "idempotency_key": KEY},
        )
        self.assertEqual(result["title"], "Личное")
        self.assertEqual(result["assignee_id"], str(AGENT))
        self.assertEqual(result["created_by"], str(AGENT))
        self.assertIsNone(result["project_id"])
        self.assertEqual(result["version"], 1)
