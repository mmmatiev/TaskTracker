import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from axis_core.agent_content import LIMIT, compact, read


SECRET = "token-rev:7"
AS_OF = "2026-12-27T06:00:00+00:00"


def mcp_size(value):
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    body = {
        "isError": False,
        "structuredContent": value,
        "content": [{"type": "text", "text": text}],
    }
    return len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode())


def collect(operation, args, fetch, secret=SECRET):
    first = read(operation, args, secret, fetch)
    if "fragment" not in first:
        return first, [first]
    parts = [first]
    cursor = first["next_content_cursor"]
    while cursor:
        part = read(operation, dict(args, content_cursor=cursor), secret, fetch)
        parts.append(part)
        cursor = part["next_content_cursor"]
        if not part["truncated"]:
            break
    return json.loads("".join(item["fragment"] for item in parts)), parts


class AgentContentTests(unittest.TestCase):
    def reset(self, fn, *args):
        with self.assertRaises(HTTPException) as error:
            fn(*args)
        self.assertEqual(error.exception.status_code, 410)
        self.assertEqual(error.exception.detail, "RESET_REQUIRED")

    def test_small_document_is_returned_whole(self):
        dto = {"id": "t1", "version": 2, "title": "Обзор"}
        self.assertEqual(read("get_task", {"task_id": "t1"}, SECRET, lambda _args: dto), dto)

    def test_page_limit_is_reduced_before_fragments(self):
        calls = []

        def fetch(args):
            calls.append(dict(args))
            limit = args.get("limit", 8)
            as_of = args.get("as_of", AS_OF)
            items = [
                {"id": str(i), "title": "задача-%s" % i, "note": "n" * 180} for i in range(limit)
            ]
            return {"items": items, "next_cursor": "p2", "truncated": True, "as_of": as_of}

        with patch("axis_core.agent_content.LIMIT", 2800):
            result = read("search", {"q": "план", "limit": 8}, SECRET, fetch)
        self.assertIn("items", result)
        self.assertLess(len(result["items"]), 8)
        self.assertGreaterEqual(len(result["items"]), 1)
        self.assertEqual(result["as_of"], AS_OF)
        self.assertEqual(result["next_cursor"], "p2")
        self.assertTrue(any(call.get("limit", 8) < 8 for call in calls))
        self.assertTrue(any(call.get("as_of") == AS_OF for call in calls[1:]))
        self.assertLessEqual(mcp_size(result), 2800)

    def test_nested_pages_shrink_with_limit(self):
        def fetch(args):
            limit = args.get("limit", 6)
            as_of = args.get("as_of", AS_OF)
            page = {
                "items": [
                    {"id": str(i), "body_md": "комментарий " + ("я" * 140)} for i in range(limit)
                ],
                "next_cursor": "c-next",
                "truncated": True,
            }
            return {
                "task": {"id": "t1", "version": 4, "title": "Карточка"},
                "sections": {"comments": page},
                "as_of": as_of,
            }

        with patch("axis_core.agent_content.LIMIT", 2800):
            result = read(
                "get_task",
                {"task_id": "t1", "limit": 6, "include": ["comments"]},
                SECRET,
                fetch,
            )
        self.assertLess(len(result["sections"]["comments"]["items"]), 6)
        self.assertEqual(result["sections"]["comments"]["next_cursor"], "c-next")
        self.assertEqual(result["as_of"], AS_OF)

    def test_unicode_and_escaping_fragments_reassemble(self):
        text = 'Привет, 😀 мир\n"цитата" и путь C:\\\\tmp\\файл плюс ' + ("ё\\" * 420)
        dto = {"project_id": "p1", "version": 3, "content_md": text, "as_of": AS_OF}

        def fetch(args):
            self.assertEqual(args.get("as_of", AS_OF), AS_OF)
            self.assertNotIn("content_cursor", args)
            return dict(dto)

        args = {"project_id": "p1", "version": 3}
        with patch("axis_core.agent_content.LIMIT", 2500):
            restored, parts = collect("get_project_context", args, fetch)
        self.assertGreater(len(parts), 1)
        self.assertEqual(restored, dto)
        joined = ""
        for index, part in enumerate(parts):
            self.assertTrue(part["fragment"])
            part["fragment"].encode("utf-8")
            self.assertLessEqual(mcp_size(part), 2500)
            joined += part["fragment"]
            last = index == len(parts) - 1
            self.assertEqual(part["truncated"], not last)
            self.assertEqual(part["next_content_cursor"] is None, last)
        self.assertIn("😀", joined)
        self.assertIn('\\"', joined)
        self.assertIn("\\\\", joined)

    def test_content_cursor_binds_args_version_and_secret(self):
        state = {"version": 5, "body": "текст " + ("\\" * 900) + " конец"}

        def fetch(args):
            return {
                "id": args["task_id"],
                "version": state["version"],
                "description_md": state["body"],
                "as_of": args.get("as_of", AS_OF),
            }

        args = {"task_id": "t9"}
        with patch("axis_core.agent_content.LIMIT", 2500):
            first = read("get_task", args, SECRET, fetch)
            self.assertTrue(first["truncated"])
            cursor = first["next_content_cursor"]
            self.assertNotIn("текст".encode(), cursor.encode())
            follow = dict(args, content_cursor=cursor)
            second = read("get_task", follow, SECRET, fetch)
            self.assertIn("fragment", second)
            self.reset(read, "get_task", dict(follow, task_id="other"), SECRET, fetch)
            self.reset(read, "get_schedule", follow, SECRET, fetch)
            self.reset(read, "get_task", follow, "other-secret", fetch)
            self.reset(
                read, "get_task", dict(args, content_cursor=cursor[:-2] + "aa"), SECRET, fetch
            )
            state["version"] = 6
            self.reset(read, "get_task", follow, SECRET, fetch)

    def test_stable_as_of_is_replayed_on_continuation(self):
        seen = []

        def fetch(args):
            seen.append(args.get("as_of"))
            as_of = args.get("as_of", AS_OF)
            return {
                "mode": "delta",
                "items": [{"kind": "decision", "text": "решение \\\\ " + ("ж" * 900)}],
                "next_cursor": "d2",
                "delta_cursor": None,
                "truncated": True,
                "as_of": as_of,
            }

        args = {"mode": "delta", "limit": 1}
        with patch("axis_core.agent_content.LIMIT", 2500):
            restored, parts = collect("get_my_tasks", args, fetch)
        self.assertGreater(len(parts), 1)
        self.assertEqual(restored["as_of"], AS_OF)
        self.assertEqual(restored["next_cursor"], "d2")
        self.assertTrue(all(value in (None, AS_OF) for value in seen))
        self.assertIn(AS_OF, seen[1:])

    def test_compact_write_keeps_ids_and_fits(self):
        body = "сдача " + ('\\"\\\\' * 400)
        result = {
            "operation_id": "op-1",
            "committed_at": AS_OF,
            "versions": [{"resource_type": "task", "id": "t1", "version": 8}],
            "data": {
                "task": {"id": "t1", "version": 8, "title": "Обзор", "status": "review"},
                "attempt": {"id": "a1", "task_id": "t1"},
                "result": {"id": "r1", "body_md": body},
                "decision": {"id": "d1", "text_md": body},
            },
        }
        args = {"task_id": "t1", "attempt_id": "a1"}
        with patch("axis_core.agent_content.LIMIT", 1800):
            self.assertGreater(mcp_size(result), 1800)
            receipt = compact(result, args)
        self.assertEqual(receipt["operation_id"], "op-1")
        self.assertEqual(receipt["versions"], result["versions"])
        self.assertEqual(
            receipt["data"],
            {
                "compact": True,
                "task_id": "t1",
                "attempt_id": "a1",
                "result_version_id": "r1",
                "decision_id": "d1",
                "read_tool": "get_task",
            },
        )
        small = {
            "operation_id": "op-2",
            "committed_at": AS_OF,
            "versions": [],
            "data": {"id": "t1"},
        }
        self.assertIs(compact(small, {}), small)

    def test_terms_only_submit_hints_context(self):
        result = {
            "operation_id": "op-3",
            "committed_at": AS_OF,
            "versions": [{"resource_type": "task", "id": "t2", "version": 3}],
            "data": {
                "task": {"id": "t2", "version": 3, "status": "review", "due": None},
                "attempt": {"id": "a2", "task_id": "t2"},
                "result": {"id": "r2", "body_md": "\\" * 800},
                "decision": {"id": "d2"},
            },
        }
        with patch("axis_core.agent_content.LIMIT", 1800):
            receipt = compact(result, {"task_id": "t2", "attempt_id": "a2"})
        self.assertEqual(receipt["data"]["result_version_id"], "r2")
        self.assertEqual(receipt["data"]["read_tool"], "get_task_context")
        self.assertNotIn("body_md", json.dumps(receipt))

    def test_default_limit_constant(self):
        self.assertEqual(LIMIT + 2048, 262144)


if __name__ == "__main__":
    unittest.main()
