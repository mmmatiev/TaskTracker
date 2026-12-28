import unittest
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from axis_core.agent_read import (
    context_block,
    current_actor,
    parse_args,
    read,
    reduced_summary,
    scrub_history,
)

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
SECRET = "cursor-secret"


class Result:
    def __iter__(self):
        return iter(self.rows)

    def __init__(self, rows):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


def sid(value):
    return str(value) if value is not None else None


class FakeConn:
    def __init__(self, store):
        self.store = store

    def execute(self, sql, params=None):
        params = tuple(params or ())
        text = " ".join(sql.split())
        store = self.store
        if "FROM decision" in text or "FROM result_version" in text:
            return Result([])
        if "FROM app_user u JOIN workspace w" in text:
            user = store["users"].get(sid(params[0]))
            if not user:
                return Result([])
            workspace = store["workspace"]
            return Result(
                [
                    {
                        "id": user["id"],
                        "workspace_id": user["workspace_id"],
                        "role": user["role"],
                        "state": user["state"],
                        "agents_suspended": workspace["agents_suspended"],
                        "owner_id": workspace["owner_id"],
                    }
                ]
            )
        if "FROM workspace WHERE id=%s FOR SHARE" in text:
            return Result([{"id": store["workspace"]["id"]}])
        if "access_revision, clock_timestamp()" in text:
            return Result([{"access_revision": store["workspace"]["access_revision"], "now": NOW}])
        if "FROM access_grant WHERE user_id=%s" in text:
            return Result([row for row in store["grants"] if sid(row["user_id"]) == sid(params[0])])
        if "to_regclass" in text:
            name = str(params[0]).split(".")[-1]
            return Result([{"rel": name if store.get(name) is not None else None}])
        if "FROM assignment WHERE workspace_id=%s AND task_id=%s" in text:
            rows = [
                row
                for row in store["assignment"]
                if sid(row["workspace_id"]) == sid(params[0])
                and sid(row["task_id"]) == sid(params[1])
            ]
            return Result(rows)
        if "FROM attempt WHERE workspace_id=%s AND id=%s" in text:
            rows = [
                row
                for row in store["attempt"]
                if sid(row["workspace_id"]) == sid(params[0]) and sid(row["id"]) == sid(params[1])
            ]
            return Result(rows)
        if "FROM attempt WHERE workspace_id=%s AND task_id=%s AND agent_id=%s" in text:
            rows = [
                row
                for row in store["attempt"]
                if sid(row["task_id"]) == sid(params[1]) and sid(row["agent_id"]) == sid(params[2])
            ]
            rows.sort(key=lambda row: (row["sequence_no"], sid(row["id"])), reverse=True)
            return Result(rows)
        if "FROM attempt WHERE workspace_id=%s AND task_id=%s AND assigned_at<=" in text:
            rows = [row for row in store["attempt"] if sid(row["task_id"]) == sid(params[1])]
            if "agent_id=%s" in text:
                rows = [row for row in rows if sid(row["agent_id"]) == sid(params[3])]
            rows.sort(key=lambda row: (row["sequence_no"], sid(row["id"])))
            return Result(rows)
        if "FROM task_link WHERE task_id=%s" in text:
            return Result([row for row in store["links"] if sid(row["task_id"]) == sid(params[0])])
        if "count(*) AS total" in text:
            kids = [
                row
                for row in store["tasks"].values()
                if sid(row.get("parent_id")) == sid(params[0])
                and row["deleted_at"] is None
                and row["archived_at"] is None
            ]
            return Result(
                [{"total": len(kids), "done": sum(1 for row in kids if row["status"] == "done")}]
            )
        if text.startswith("SELECT id FROM task WHERE workspace_id=%s AND id=ANY(%s)"):
            wanted = {sid(item) for item in params[1]}
            rows = []
            for task_id, row in store["tasks"].items():
                if task_id in wanted and self._task_visible(row, store):
                    rows.append({"id": row["id"]})
            return Result(rows)
        if "FROM task WHERE workspace_id=%s AND id=%s" in text:
            row = store["tasks"].get(sid(params[1]))
            if row and sid(row["workspace_id"]) == sid(params[0]):
                return Result([row])
            return Result([])
        if "FROM task WHERE id=%s AND version=%s" in text:
            row = store["tasks"].get(sid(params[0]))
            if row and row["version"] == params[1]:
                return Result([row])
            return Result([])
        if (
            "FROM task WHERE workspace_id=%s AND id=%s" not in text
            and "FROM task WHERE id=%s" in text
        ):
            row = store["tasks"].get(sid(params[0]))
            return Result([row] if row else [])
        if "current_context_revision FROM project" in text:
            row = store["projects"].get(sid(params[1]))
            return Result([row] if row else [])
        if "FROM project WHERE workspace_id=%s AND id=%s" in text:
            row = store["projects"].get(sid(params[1]))
            if row and sid(row["workspace_id"]) == sid(params[0]):
                return Result([row])
            return Result([])
        if "FROM project_context_revision" in text and "markdown, sources" in text:
            row = store["revisions"].get((sid(params[1]), params[2]))
            return Result([row] if row else [])
        if "FROM project_context_revision" in text and "project_id=%s AND revision=%s" in text:
            row = store["revisions"].get((sid(params[1]), params[2]))
            return Result([row] if row else [])
        if "FROM project_context_revision WHERE workspace_id=%s AND project_id=%s" in text:
            rows = [
                row
                for (project_id, _rev), row in store["revisions"].items()
                if project_id == sid(params[1])
            ]
            return Result(rows[:1])
        if "FROM task_comment WHERE workspace_id=%s AND id=%s" in text:
            row = store["comments"].get(sid(params[1]))
            return Result([row] if row else [])
        if "FROM checklist_item WHERE workspace_id=%s AND task_id=%s" in text:
            rows = [row for row in store["checklist"] if sid(row["task_id"]) == sid(params[1])]
            return Result(rows)
        if "FROM task_comment WHERE workspace_id=%s AND task_id=%s" in text:
            rows = [
                row for row in store["comments"].values() if sid(row["task_id"]) == sid(params[1])
            ]
            return Result(rows)
        if "FROM history_event WHERE workspace_id=%s AND task_id=%s" in text:
            rows = [row for row in store["history"] if sid(row["task_id"]) == sid(params[1])]
            return Result(rows)
        if "FROM task WHERE workspace_id=%s AND created_at<=" in text:
            rows = [
                row
                for row in store["tasks"].values()
                if sid(row["workspace_id"]) == sid(params[0])
                and row["deleted_at"] is None
                and row["archived_at"] is None
                and self._task_visible(row, store)
            ]
            return Result(rows)
        if "FROM project WHERE workspace_id=%s AND created_at<=" in text:
            return Result([])
        raise AssertionError(text)

    def _task_visible(self, row, store):
        actor = store["actor"]
        if actor["role"] == "owner":
            return True
        if row["project_id"] is None and sid(row["created_by"]) == sid(actor["owner_id"]):
            return False
        grants = [g for g in store["grants"] if sid(g["user_id"]) == sid(actor["id"])]
        denied = any(
            g["permission"] == "read_task"
            and g["effect"] == "deny"
            and (
                (g["scope_kind"] == "task" and sid(g["task_id"]) == sid(row["id"]))
                or (
                    g["scope_kind"] == "project"
                    and row["project_id"]
                    and sid(g["project_id"]) == sid(row["project_id"])
                )
            )
            for g in grants
        )
        if denied:
            return False
        return any(
            g["permission"] == "read_task"
            and g["effect"] == "allow"
            and (
                (g["scope_kind"] == "task" and sid(g["task_id"]) == sid(row["id"]))
                or (
                    g["scope_kind"] == "project"
                    and row["project_id"]
                    and sid(g["project_id"]) == sid(row["project_id"])
                )
            )
            for g in grants
        )


def grant(user_id, permission, effect, kind, object_id, workspace_id):
    return {
        "user_id": user_id,
        "permission": permission,
        "effect": effect,
        "scope_kind": kind,
        "workspace_id": workspace_id,
        "project_id": object_id if kind == "project" else None,
        "task_id": object_id if kind == "task" else None,
        "participant_id": object_id if kind == "participant" else None,
    }


def task_row(**fields):
    row = {
        "id": uuid4(),
        "workspace_id": None,
        "title": "Карточка",
        "description_md": "Текст",
        "status": "planned",
        "priority": 3,
        "project_id": None,
        "section_id": None,
        "parent_id": None,
        "assignee_id": None,
        "plan_date": None,
        "available_from_date": None,
        "available_from_at": None,
        "available_from_timezone": None,
        "due_date": None,
        "due_at": None,
        "due_timezone": None,
        "blocked_reason": None,
        "completed_at": None,
        "archived_at": None,
        "deleted_at": None,
        "series_id": None,
        "series_local_date": None,
        "version": 1,
        "created_by": None,
        "created_at": NOW,
        "updated_at": NOW,
    }
    row.update(fields)
    return row


class AgentReadTests(unittest.TestCase):
    def setUp(self):
        self.workspace_id = uuid4()
        self.owner_id = uuid4()
        self.agent_id = uuid4()
        self.other_id = uuid4()
        self.project_id = uuid4()
        self.task_id = uuid4()
        self.hidden_id = uuid4()
        self.assignment_id = uuid4()
        self.attempt_id = uuid4()
        self.store = {
            "workspace": {
                "id": self.workspace_id,
                "owner_id": self.owner_id,
                "agents_suspended": False,
                "access_revision": 1,
            },
            "users": {
                sid(self.owner_id): {
                    "id": self.owner_id,
                    "workspace_id": self.workspace_id,
                    "role": "owner",
                    "state": "active",
                },
                sid(self.agent_id): {
                    "id": self.agent_id,
                    "workspace_id": self.workspace_id,
                    "role": "executor",
                    "state": "active",
                },
            },
            "grants": [],
            "tasks": {},
            "projects": {},
            "revisions": {},
            "links": [],
            "checklist": [],
            "comments": {},
            "history": [],
            "assignment": [],
            "attempt": [],
            "actor": None,
        }
        self.conn = FakeConn(self.store)
        self.actor = {"id": self.agent_id}

    def visible_project_task(self):
        project = {
            "id": self.project_id,
            "workspace_id": self.workspace_id,
            "name": "Диплом",
            "goal": None,
            "description_md": None,
            "status": "active",
            "status_before_archive": None,
            "due_date": None,
            "due_at": None,
            "due_timezone": None,
            "current_context_revision": 2,
            "version": 2,
            "created_at": NOW,
            "updated_at": NOW,
        }
        task = task_row(
            id=self.task_id,
            workspace_id=self.workspace_id,
            project_id=self.project_id,
            created_by=self.owner_id,
            title="Обзор",
        )
        hidden = task_row(
            id=self.hidden_id,
            workspace_id=self.workspace_id,
            project_id=self.project_id,
            created_by=self.owner_id,
            title="Скрытая",
            parent_id=self.task_id,
        )
        self.store["projects"][sid(self.project_id)] = project
        self.store["tasks"][sid(self.task_id)] = task
        self.store["tasks"][sid(self.hidden_id)] = hidden
        self.store["revisions"][(sid(self.project_id), 1)] = {
            "project_id": self.project_id,
            "revision": 1,
            "author_id": self.owner_id,
            "created_at": NOW,
            "markdown": "Старые инструкции",
            "sources": [],
        }
        self.store["revisions"][(sid(self.project_id), 2)] = {
            "project_id": self.project_id,
            "revision": 2,
            "author_id": self.owner_id,
            "created_at": NOW,
            "markdown": "Новые инструкции",
            "sources": [],
        }
        self.store["assignment"] = [
            {
                "id": self.assignment_id,
                "workspace_id": self.workspace_id,
                "task_id": self.task_id,
                "terms": {
                    "expected_result_md": "Сдать обзор",
                    "acceptance_criteria": ["полнота"],
                    "restrictions_md": "",
                    "materials": [],
                    "reviewer_id": sid(self.owner_id),
                    "author_id": sid(self.owner_id),
                    "review_duration_minutes": None,
                    "update_interval_minutes": None,
                },
                "active_attempt_id": self.attempt_id,
            }
        ]
        self.store["attempt"] = [
            {
                "id": self.attempt_id,
                "assignment_id": self.assignment_id,
                "task_id": self.task_id,
                "workspace_id": self.workspace_id,
                "agent_id": self.agent_id,
                "state": "accepted",
                "sequence_no": 1,
                "terms": self.store["assignment"][0]["terms"],
                "used_project_id": self.project_id,
                "project_context_version": 1,
                "assigned_at": NOW,
                "accepted_at": NOW,
                "started_at": None,
                "last_progress_at": None,
                "ended_at": None,
                "progress_percent": None,
                "progress_md": None,
                "stop_reason": None,
                "current_result_version_id": None,
            }
        ]
        self.store["actor"] = {
            "id": self.agent_id,
            "role": "executor",
            "owner_id": self.owner_id,
        }
        return task

    def fail_status(self, status, fn, *args):
        with self.assertRaises(HTTPException) as error:
            fn(*args)
        self.assertEqual(error.exception.status_code, status)
        return error.exception

    def test_parse_args_accepts_json_object_string(self):
        self.assertEqual(parse_args('{"task_id":"x"}')["task_id"], "x")
        self.fail_status(422, parse_args, "[]")

    def test_reduced_summary_hides_private_card_fields(self):
        row = task_row(id=self.task_id, title="Личное", created_by=self.owner_id)
        data = reduced_summary(row, self.attempt_id)
        self.assertEqual(set(data), {"id", "version", "status", "due", "active_attempt_id"})
        self.assertNotIn("title", data)

    def test_suspended_and_revoked_credentials_are_denied(self):
        self.store["users"][sid(self.agent_id)]["state"] = "suspended"
        self.fail_status(403, read, self.conn, self.actor, "search", {"q": "обзор"}, SECRET)
        self.store["users"][sid(self.agent_id)]["state"] = "revoked"
        self.fail_status(
            403, read, self.conn, self.actor, "get_task", {"task_id": sid(self.task_id)}, SECRET
        )
        self.store["users"][sid(self.agent_id)]["state"] = "active"
        self.store["workspace"]["agents_suspended"] = True
        self.fail_status(
            403, read, self.conn, self.actor, "get_task", {"task_id": sid(self.task_id)}, SECRET
        )

    def test_get_task_hides_personal_card_and_terms_only_access(self):
        personal = task_row(
            id=self.task_id,
            workspace_id=self.workspace_id,
            created_by=self.owner_id,
            title="Личное дело",
        )
        self.store["tasks"][sid(self.task_id)] = personal
        self.store["grants"] = [
            grant(self.agent_id, "read_terms", "allow", "task", self.task_id, self.workspace_id)
        ]
        self.store["assignment"] = [
            {
                "id": self.assignment_id,
                "workspace_id": self.workspace_id,
                "task_id": self.task_id,
                "terms": {"expected_result_md": "Сделать", "materials": []},
                "active_attempt_id": self.attempt_id,
            }
        ]
        self.store["attempt"] = [
            {
                "id": self.attempt_id,
                "assignment_id": self.assignment_id,
                "task_id": self.task_id,
                "workspace_id": self.workspace_id,
                "agent_id": self.agent_id,
                "state": "assigned",
                "sequence_no": 1,
                "terms": {"expected_result_md": "Сделать", "materials": []},
                "used_project_id": None,
                "project_context_version": None,
                "assigned_at": NOW,
                "accepted_at": None,
                "started_at": None,
                "last_progress_at": None,
                "ended_at": None,
                "progress_percent": None,
                "progress_md": None,
                "stop_reason": None,
                "current_result_version_id": None,
            }
        ]
        self.fail_status(
            404, read, self.conn, self.actor, "get_task", {"task_id": sid(self.task_id)}, SECRET
        )
        data = read(
            self.conn, self.actor, "get_task_context", {"task_id": sid(self.task_id)}, SECRET
        )
        self.assertEqual(set(data["task"]), {"id", "version", "status", "due", "active_attempt_id"})
        self.assertEqual(data["terms"]["expected_result_md"], "Сделать")
        self.assertNotIn("title", data["task"])
        self.assertEqual(data["decisions"]["items"], [])

    def test_card_read_redacts_hidden_parent_history_and_links(self):
        task = self.visible_project_task()
        task["parent_id"] = self.hidden_id
        self.store["tasks"][sid(self.hidden_id)]["parent_id"] = None
        self.store["grants"] = [
            grant(self.agent_id, "read_task", "allow", "task", self.task_id, self.workspace_id),
            grant(
                self.agent_id,
                "read_project",
                "allow",
                "project",
                self.project_id,
                self.workspace_id,
            ),
        ]
        self.store["links"] = [
            {
                "task_id": self.task_id,
                "url": "https://example.test/hidden",
                "label": None,
                "source_kind": "owner_instruction",
                "author_id": self.owner_id,
                "source_id": self.project_id,
                "source_revision": 1,
                "created_at": NOW,
            }
        ]
        self.store["history"] = [
            {
                "id": uuid4(),
                "action": "task.child",
                "actor_type": "user",
                "actor_id": self.owner_id,
                "occurred_at": NOW,
                "operation_id": uuid4(),
                "task_id": self.task_id,
                "task_version": 1,
                "attempt_id": None,
                "decision_id": None,
                "result_version_id": None,
                "data": {"child_id": sid(self.hidden_id), "content_md": "секрет"},
            }
        ]
        card = read(self.conn, self.actor, "get_task", {"task_id": sid(self.task_id)}, SECRET)
        self.assertIsNone(card["parent_id"])
        self.assertEqual(card["links"][0]["source_kind"], "owner_instruction")
        receipt = dict(card)
        self.store["grants"] = [
            grant(self.agent_id, "read_task", "allow", "task", self.task_id, self.workspace_id)
        ]
        card = read(self.conn, self.actor, "get_task", {"task_id": sid(self.task_id)}, SECRET)
        self.assertEqual(card["links"], [])
        from axis_core.agent_write import project_receipt

        replay = project_receipt(
            self.conn,
            current_actor(self.conn, self.actor),
            "update_task",
            {"action": "patch"},
            receipt,
        )
        self.assertEqual(replay["links"], [])
        history = read(
            self.conn,
            self.actor,
            "get_task",
            {"task_id": sid(self.task_id), "include": ["history"]},
            SECRET,
        )
        self.assertNotIn("child_id", history["sections"]["history"]["items"][0]["data"])
        self.assertNotIn("content_md", history["sections"]["history"]["items"][0]["data"])

    def test_context_marks_update_and_old_revision_needs_current_project_right(self):
        self.visible_project_task()
        self.store["grants"] = [
            grant(
                self.agent_id, "read_task", "allow", "project", self.project_id, self.workspace_id
            ),
            grant(
                self.agent_id,
                "read_project",
                "allow",
                "project",
                self.project_id,
                self.workspace_id,
            ),
        ]
        context = read(
            self.conn, self.actor, "get_task_context", {"task_id": sid(self.task_id)}, SECRET
        )
        self.assertEqual(context["project_context"]["used_version"], 1)
        self.assertEqual(context["project_context"]["current_version"], 2)
        self.assertTrue(context["project_context"]["changed_since_accept"])
        old = read(
            self.conn,
            self.actor,
            "get_project_context",
            {"project_id": sid(self.project_id), "version": 1},
            SECRET,
        )
        self.assertEqual(old["content_md"], "Старые инструкции")
        self.assertEqual(old["current_context_version"], 2)
        self.store["grants"] = [
            grant(
                self.agent_id, "read_task", "allow", "project", self.project_id, self.workspace_id
            )
        ]
        self.fail_status(
            404,
            read,
            self.conn,
            self.actor,
            "get_project_context",
            {"project_id": sid(self.project_id), "version": 1},
            SECRET,
        )
        context = read(
            self.conn, self.actor, "get_task_context", {"task_id": sid(self.task_id)}, SECRET
        )
        self.assertNotIn("project_context", context)

    def test_project_move_with_same_revision_number_counts_as_change(self):
        self.visible_project_task()
        other = uuid4()
        self.store["projects"][sid(other)] = dict(
            self.store["projects"][sid(self.project_id)], id=other, current_context_revision=1
        )
        self.store["tasks"][sid(self.task_id)]["project_id"] = other
        self.store["grants"] = [
            grant(
                self.agent_id,
                "read_project",
                "allow",
                "project",
                self.project_id,
                self.workspace_id,
            ),
            grant(self.agent_id, "read_project", "allow", "project", other, self.workspace_id),
        ]
        actor = {
            "id": self.agent_id,
            "workspace_id": self.workspace_id,
            "role": "executor",
            "state": "active",
            "agents_suspended": False,
            "owner_id": self.owner_id,
        }
        block = context_block(
            self.conn, actor, self.store["tasks"][sid(self.task_id)], self.store["attempt"][0]
        )
        self.assertTrue(block["changed_since_accept"])
        self.assertEqual(block["used_project_id"], sid(self.project_id))
        self.assertEqual(block["project_id"], sid(other))

    def test_empty_decisions_results_and_unknown_operations(self):
        self.visible_project_task()
        self.store["grants"] = [
            grant(self.agent_id, "read_task", "allow", "task", self.task_id, self.workspace_id)
        ]
        data = read(
            self.conn,
            self.actor,
            "get_task",
            {"task_id": sid(self.task_id), "include": ["results"]},
            SECRET,
        )
        self.assertEqual(data["sections"]["results"]["items"], [])
        self.fail_status(
            404,
            read,
            self.conn,
            self.actor,
            "get_task",
            {"task_id": sid(self.task_id), "result_version_id": sid(uuid4())},
            SECRET,
        )
        self.fail_status(422, read, self.conn, self.actor, "get_my_tasks", {}, SECRET)
        data = read(
            self.conn,
            self.actor,
            "get_task_context",
            {"task_id": sid(self.task_id), "parts": ["terms", "decisions"]},
            SECRET,
        )
        self.assertEqual(data["decisions"]["items"], [])
        self.assertIn("terms", data)

    def test_search_rechecks_actor_and_fills_visible_attempt(self):
        self.visible_project_task()
        self.store["grants"] = [
            grant(self.agent_id, "read_task", "allow", "task", self.task_id, self.workspace_id)
        ]
        page = read(self.conn, self.actor, "search", {"q": "Обзор", "types": ["task"]}, SECRET)
        self.assertEqual(page["items"][0]["task"]["id"], sid(self.task_id))
        self.assertEqual(page["items"][0]["task"]["active_attempt_id"], sid(self.attempt_id))
        self.assertNotIn(sid(self.hidden_id), [item["task"]["id"] for item in page["items"]])
        self.store["users"][sid(self.agent_id)]["state"] = "suspended"
        self.fail_status(403, read, self.conn, self.actor, "search", {"q": "Обзор"}, SECRET)

    def test_scrub_history_drops_hidden_ids(self):
        self.visible_project_task()
        self.store["grants"] = [
            grant(self.agent_id, "read_task", "allow", "task", self.task_id, self.workspace_id)
        ]
        actor = {
            "id": self.agent_id,
            "workspace_id": self.workspace_id,
            "role": "executor",
            "state": "active",
            "agents_suspended": False,
            "owner_id": self.owner_id,
        }
        item = scrub_history(
            self.conn,
            actor,
            {"data": {"child_id": sid(self.hidden_id), "parent_id": sid(self.task_id)}},
            self.store["tasks"][sid(self.task_id)],
        )
        self.assertEqual(item["data"], {"parent_id": sid(self.task_id)})


if __name__ == "__main__":
    unittest.main()
