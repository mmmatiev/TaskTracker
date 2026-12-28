import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from axis_core.agent_feed import decode_cursor, encode_cursor, my_tasks, parse_args, terms_summary
from axis_core.tasks import summary_dto

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
SECRET = "token-revision-secret"


class Result:
    def __iter__(self):
        return iter(self.rows)

    def __init__(self, rows):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


def stamp(value):
    return None if value is None else value if isinstance(value, str) else value.isoformat()


class FakeConn:
    def __init__(self):
        self.workspace = {"access_revision": 1, "change_position": 0, "now": NOW}
        self.grants, self.tasks, self.attempts, self.projects = [], {}, {}, {}
        self.changes, self.history, self.assignments = [], [], {}

    def execute(self, sql, args=None):
        text, args = " ".join(sql.split()), list(args or [])
        if "FROM decision" in sql:
            return Result([])
        if "FOR SHARE" in text:
            return Result([{"id": args[0]}])
        if "FROM workspace" in text:
            return Result([self.workspace])
        if text.startswith("SELECT * FROM access_grant"):
            return Result([g for g in self.grants if str(g["user_id"]) == str(args[0])])
        if "FROM project" in text:
            row = self.projects.get(str(args[1]))
            return Result([row] if row else [])
        if "MIN(position)" in text:
            positions = [c["position"] for c in self.changes]
            return Result([{"oldest": min(positions) if positions else None}])
        if "FROM change_entry" in text:
            rows = [c for c in self.changes if args[1] < c["position"] <= args[2]]
            return Result(sorted(rows, key=lambda c: c["position"])[: args[3]])
        if "FROM history_event" in text:
            hits = [
                h
                for h in self.history
                if str(h["task_id"]) == str(args[1]) and h["action"] == "task.move"
            ]
            return Result([{"hit": 1}] if hits else [])
        if "FROM assignment" in text:
            row = self.assignments.get(str(args[1]))
            return Result([row] if row else [])
        if "FROM attempt a" in text:
            return Result(self._executor_rows(args, text))
        if "id=ANY" in text or "id = ANY" in text:
            wanted = {str(i) for i in args[1]}
            rows = []
            for task in self.tasks.values():
                if str(task["id"]) not in wanted:
                    continue
                if any(self._grant(g["user_id"], "read_task", task) for g in self.grants):
                    rows.append({"id": task["id"]})
            return Result(rows)
        if "FROM attempt" in text and "agent_id=%s" in text:
            rows = [
                a
                for a in self.attempts.values()
                if str(a["task_id"]) == str(args[1]) and str(a["agent_id"]) == str(args[2])
            ]
            rows.sort(key=lambda a: a["sequence_no"], reverse=True)
            return Result(rows[:1])
        if "FROM attempt" in text:
            row = self.attempts.get(str(args[1]))
            return Result([row] if row else [])
        if "FROM task" in text and "created_at" in text:
            return Result(self._viewer_rows(args, text))
        if "FROM task" in text:
            row = self.tasks.get(str(args[1]))
            return Result([row] if row else [])
        raise AssertionError(text)

    def _grant(self, user_id, permission, task):
        allow = deny = False
        for grant in self.grants:
            if str(grant["user_id"]) != str(user_id) or grant["permission"] != permission:
                continue
            match = (
                grant["scope_kind"] == "task" and str(grant["task_id"]) == str(task["id"])
            ) or (
                grant["scope_kind"] == "project"
                and task["project_id"]
                and str(grant["project_id"]) == str(task["project_id"])
            )
            if match and grant["effect"] == "deny":
                deny = True
            if match and grant["effect"] == "allow":
                allow = True
        return allow and not deny

    def _card(self, actor_id, owner_id, task):
        if task["project_id"] is None and str(task["created_by"]) == str(owner_id):
            return False
        return self._grant(actor_id, "read_task", task)

    def _terms(self, actor_id, task):
        return self._grant(actor_id, "read_terms", task) or (
            task["project_id"] is not None and self._grant(actor_id, "read_task", task)
        )

    def _live(self, task):
        return task and task["archived_at"] is None and task["deleted_at"] is None

    def _executor_rows(self, args, text):
        wid, agent_id, _states, as_of = args[0], args[1], args[2], args[3]
        owner_id = args[4]
        rest = args[10:]
        after = (stamp(rest[0]), str(rest[1])) if "assigned_at, a.id) >" in text else None
        limit = rest[-1]
        rows = []
        for attempt in self.attempts.values():
            task = self.tasks.get(str(attempt["task_id"]))
            if (
                str(attempt["workspace_id"]) != str(wid)
                or str(attempt["agent_id"]) != str(agent_id)
                or attempt["ended_at"] is not None
                or stamp(attempt["assigned_at"]) > stamp(as_of)
                or not self._live(task)
            ):
                continue
            if not (self._card(agent_id, owner_id, task) or self._terms(agent_id, task)):
                continue
            key = (stamp(attempt["assigned_at"]), str(attempt["id"]))
            if after and key <= after:
                continue
            row = dict(task)
            row.update(
                {
                    "attempt_row_id": attempt["id"],
                    "state": attempt["state"],
                    "sequence_no": attempt["sequence_no"],
                    "assigned_at": attempt["assigned_at"],
                    "used_project_id": attempt["used_project_id"],
                    "project_context_version": attempt["project_context_version"],
                    "current_result_version_id": attempt["current_result_version_id"],
                    "agent_id": attempt["agent_id"],
                    "ended_at": attempt["ended_at"],
                    "accepted_at": attempt["accepted_at"],
                }
            )
            rows.append(row)
        rows.sort(key=lambda r: (stamp(r["assigned_at"]), str(r["attempt_row_id"])))
        return rows[:limit]

    def _viewer_rows(self, args, text):
        wid, as_of, owner_id, actor_id = args[0], args[1], args[2], args[3]
        rest = args[6:]
        after = (stamp(rest[0]), str(rest[1])) if "created_at, task.id) >" in text else None
        limit = rest[-1]
        rows = []
        for task in self.tasks.values():
            if (
                str(task["workspace_id"]) != str(wid)
                or stamp(task["created_at"]) > stamp(as_of)
                or not self._live(task)
            ):
                continue
            if not self._card(actor_id, owner_id, task):
                continue
            key = (stamp(task["created_at"]), str(task["id"]))
            if after and key <= after:
                continue
            rows.append(task)
        rows.sort(key=lambda t: (stamp(t["created_at"]), str(t["id"])))
        return rows[:limit]


def ids():
    return {
        name: uuid4()
        for name in (
            "workspace",
            "owner",
            "agent",
            "other",
            "project",
            "task",
            "task2",
            "attempt",
            "attempt2",
            "assignment",
            "parent",
        )
    }


def actor_for(keys, role="executor", **extra):
    data = {
        "id": keys["agent"],
        "workspace_id": keys["workspace"],
        "role": role,
        "owner_id": keys["owner"],
        "agents_suspended": False,
        "state": "active",
    }
    data.update(extra)
    return data


def task_row(keys, task_id, **extra):
    row = {
        "id": task_id,
        "workspace_id": keys["workspace"],
        "title": "Личный обзор",
        "status": "planned",
        "priority": 2,
        "project_id": None,
        "section_id": None,
        "parent_id": None,
        "assignee_id": keys["agent"],
        "plan_date": None,
        "due_date": None,
        "due_at": None,
        "due_timezone": None,
        "version": 3,
        "created_by": keys["owner"],
        "created_at": NOW,
        "updated_at": NOW,
        "archived_at": None,
        "deleted_at": None,
    }
    row.update(extra)
    return row


def attempt_row(keys, attempt_id, task_id, **extra):
    row = {
        "id": attempt_id,
        "workspace_id": keys["workspace"],
        "task_id": task_id,
        "assignment_id": keys["assignment"],
        "agent_id": keys["agent"],
        "sequence_no": 1,
        "state": "assigned",
        "used_project_id": None,
        "project_context_version": None,
        "assigned_at": NOW,
        "accepted_at": None,
        "ended_at": None,
        "current_result_version_id": None,
    }
    row.update(extra)
    return row


def grant(keys, permission, scope="task", scope_id=None, effect="allow"):
    scope_id = scope_id or keys["task"]
    return {
        "user_id": keys["agent"],
        "permission": permission,
        "effect": effect,
        "scope_kind": scope,
        "workspace_id": keys["workspace"],
        "project_id": scope_id if scope == "project" else None,
        "task_id": scope_id if scope == "task" else None,
        "participant_id": None,
    }


def change(keys, position, **extra):
    row = {
        "position": position,
        "entity_kind": "task",
        "entity_id": keys["task"],
        "entity_version": 4,
        "task_id": keys["task"],
        "action": "upsert",
        "occurred_at": NOW,
        "subject_user_id": keys["agent"],
        "attempt_id": keys["attempt"],
    }
    row.update(extra)
    return row


class CursorTests(unittest.TestCase):
    def test_cursor_roundtrip_and_reset_on_tamper(self):
        payload = {"mode": "delta", "position": 4}
        token = encode_cursor(payload, SECRET)
        self.assertEqual(decode_cursor(token, SECRET), payload)
        with self.assertRaises(HTTPException) as error:
            decode_cursor(token, "other-secret")
        self.assertEqual(
            (error.exception.status_code, error.exception.detail), (410, "RESET_REQUIRED")
        )

    def test_terms_summary_hides_personal_card_fields(self):
        keys = ids()
        reduced = terms_summary(task_row(keys, keys["task"]), keys["attempt"])
        self.assertEqual(set(reduced), {"id", "version", "status", "due", "active_attempt_id"})
        self.assertNotIn("title", reduced)
        self.assertEqual(summary_dto(task_row(keys, keys["task"]))["title"], "Личный обзор")

    def test_delta_without_cursor_requires_reset(self):
        with self.assertRaises(HTTPException) as error:
            parse_args({"mode": "delta"})
        self.assertEqual(error.exception.status_code, 410)


class FeedTests(unittest.TestCase):
    def world(self, terms_only=True, second=False):
        keys, conn = ids(), FakeConn()
        conn.tasks[str(keys["task"])] = task_row(keys, keys["task"])
        conn.attempts[str(keys["attempt"])] = attempt_row(keys, keys["attempt"], keys["task"])
        conn.assignments[str(keys["task"])] = {"active_attempt_id": keys["attempt"]}
        if terms_only:
            conn.grants.append(grant(keys, "read_terms"))
        else:
            conn.tasks[str(keys["task"])]["project_id"] = keys["project"]
            conn.grants.append(grant(keys, "read_task", "project", keys["project"]))
            conn.projects[str(keys["project"])] = {"current_context_revision": 2}
        if second:
            later = NOW + timedelta(minutes=1)
            conn.workspace["now"] = later
            conn.tasks[str(keys["task2"])] = task_row(
                keys, keys["task2"], title="Вторая", created_at=later
            )
            conn.attempts[str(keys["attempt2"])] = attempt_row(
                keys, keys["attempt2"], keys["task2"], assigned_at=later
            )
            conn.grants.append(grant(keys, "read_terms", scope_id=keys["task2"]))
        return keys, conn

    def test_snapshot_keeps_assigned_state_watermark_and_terms(self):
        keys, conn = self.world(second=True)
        actor = actor_for(keys)
        first = my_tasks(conn, actor, {"limit": 1}, SECRET)
        self.assertEqual(first["items"][0]["attempt"]["state"], "assigned")
        self.assertTrue(first["truncated"])
        self.assertIsNone(first["delta_cursor"])
        self.assertNotIn("title", first["items"][0]["task"])
        second = my_tasks(conn, actor, {"limit": 1, "cursor": first["next_cursor"]}, SECRET)
        self.assertFalse(second["truncated"])
        self.assertEqual(decode_cursor(second["delta_cursor"], SECRET)["position"], 0)

    def test_closed_and_working_states(self):
        keys, conn = self.world()
        conn.attempts[str(keys["attempt"])]["state"] = "working"
        page = my_tasks(conn, actor_for(keys), {}, SECRET)
        self.assertEqual(page["items"][0]["attempt"]["state"], "working")
        conn.attempts[str(keys["attempt"])].update(ended_at=NOW, state="closed")
        self.assertEqual(my_tasks(conn, actor_for(keys), {}, SECRET)["items"], [])

    def test_delta_upsert_reset_and_remove(self):
        keys, conn = self.world()
        actor = actor_for(keys)
        snap = my_tasks(conn, actor, {}, SECRET)
        conn.workspace["change_position"] = 1
        conn.tasks[str(keys["task"])]["version"] = 4
        conn.changes.append(change(keys, 1))
        delta = my_tasks(conn, actor, {"mode": "delta", "cursor": snap["delta_cursor"]}, SECRET)
        self.assertEqual(delta["items"][0]["kind"], "upsert")
        self.assertEqual(delta["items"][0]["task"]["version"], 4)
        conn.workspace["access_revision"] = 2
        with self.assertRaises(HTTPException) as revoked:
            my_tasks(conn, actor, {"mode": "delta", "cursor": snap["delta_cursor"]}, SECRET)
        self.assertEqual(revoked.exception.status_code, 410)
        conn.workspace["access_revision"] = 1
        stale = decode_cursor(snap["delta_cursor"], SECRET)
        stale["at"] = (NOW - timedelta(days=31)).isoformat()
        with self.assertRaises(HTTPException) as expired:
            my_tasks(conn, actor, {"mode": "delta", "cursor": encode_cursor(stale, SECRET)}, SECRET)
        self.assertEqual(expired.exception.detail, "RESET_REQUIRED")
        conn.workspace["change_position"] = 5
        conn.changes = [change(keys, 5)]
        with self.assertRaises(HTTPException) as gap:
            my_tasks(conn, actor, {"mode": "delta", "cursor": snap["delta_cursor"]}, SECRET)
        self.assertEqual(gap.exception.status_code, 410)

    def test_remove_and_lost_access_including_move(self):
        keys, conn = self.world()
        actor = actor_for(keys)
        snap = my_tasks(conn, actor, {}, SECRET)
        conn.attempts[str(keys["attempt"])].update(ended_at=NOW, state="closed")
        conn.workspace["change_position"] = 1
        conn.changes.append(
            change(keys, 1, entity_kind="attempt", entity_id=keys["attempt"], action="remove")
        )
        delta = my_tasks(conn, actor, {"mode": "delta", "cursor": snap["delta_cursor"]}, SECRET)
        self.assertEqual(delta["items"][0]["attempt_id"], str(keys["attempt"]))
        keys2, conn2 = self.world(terms_only=False)
        viewer = actor_for(keys2, role="viewer")
        snap2 = my_tasks(conn2, viewer, {}, SECRET)
        conn2.tasks[str(keys2["task"])]["project_id"] = uuid4()
        conn2.workspace["change_position"] = 1
        conn2.history.append({"task_id": keys2["task"], "action": "task.move"})
        conn2.changes.append(change(keys2, 1))
        with self.assertRaises(HTTPException) as moved:
            my_tasks(conn2, viewer, {"mode": "delta", "cursor": snap2["delta_cursor"]}, SECRET)
        self.assertEqual(moved.exception.detail, "RESET_REQUIRED")

    def test_rights_parents_shrink_and_suspension(self):
        keys, conn = self.world(terms_only=False)
        conn.tasks[str(keys["parent"])] = task_row(keys, keys["parent"], title="Скрытый родитель")
        conn.tasks[str(keys["task"])]["parent_id"] = keys["parent"]
        page = my_tasks(conn, actor_for(keys, role="viewer"), {}, SECRET)
        self.assertEqual(page["items"][0]["task"]["title"], "Личный обзор")
        self.assertIsNone(page["items"][0]["task"]["parent_id"])
        conn.tasks[str(keys["task"])]["project_id"] = None
        self.assertEqual(my_tasks(conn, actor_for(keys, role="viewer"), {}, SECRET)["items"], [])
        keys2, conn2 = self.world(second=True)
        with patch("axis_core.agent_feed.PAGE_BYTES", 80):
            first = my_tasks(conn2, actor_for(keys2), {"limit": 2}, SECRET)
        self.assertEqual(len(first["items"]), 1)
        self.assertTrue(first["truncated"])
        rest = my_tasks(
            conn2, actor_for(keys2), {"limit": 2, "cursor": first["next_cursor"]}, SECRET
        )
        self.assertEqual(len(rest["items"]), 1)
        with self.assertRaises(HTTPException) as suspended:
            my_tasks(conn2, actor_for(keys2, agents_suspended=True), {}, SECRET)
        self.assertEqual(suspended.exception.status_code, 403)
        other = my_tasks(conn2, actor_for(keys2, id=keys2["other"]), {}, SECRET)
        self.assertEqual(other["items"], [])
