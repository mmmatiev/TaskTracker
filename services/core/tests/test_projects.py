import unittest
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from axis_core.projects import (
    BIGINT_MAX,
    check_version,
    context_dto,
    int_ok,
    name_ok,
    parse_due,
    parse_sources,
    project_dto,
    revision_meta_dto,
    section_dto,
    text_ok,
    validate_project_fields,
    version_ok,
)


class ProjectValidationTests(unittest.TestCase):
    def test_name_and_text_limits(self):
        self.assertTrue(name_ok("Учёба"))
        self.assertFalse(name_ok(" "))
        self.assertFalse(name_ok("x" * 201))
        self.assertFalse(name_ok("bad\x00name"))
        self.assertTrue(text_ok("ok"))
        self.assertFalse(text_ok("x" * (64 * 1024 + 1)))
        data = {"name": "  Plan  "}
        validate_project_fields(data)
        self.assertIsNone(data["goal"])
        with self.assertRaises(HTTPException) as ex:
            validate_project_fields({"name": "Plan", "status": "active"})
        self.assertEqual(ex.exception.status_code, 422)

    def test_due_and_bigint_bounds(self):
        self.assertEqual(
            parse_due({"kind": "date", "date": "2026-12-20", "timezone": "UTC"})[0].isoformat(),
            "2026-12-20",
        )
        self.assertIsNotNone(parse_due({"kind": "datetime", "at": "2026-12-20T18:00:00+03:00"})[1])
        for value in (
            {"kind": "date", "date": "2026-12-20"},
            {"kind": "datetime", "at": "2026-12-20T18:00:00"},
            {"kind": "date", "date": "2026-13-01", "timezone": "UTC"},
        ):
            with self.subTest(value=value), self.assertRaises(HTTPException):
                parse_due(value)
        self.assertTrue(version_ok(1))
        self.assertFalse(version_ok(0))
        self.assertFalse(version_ok(True))
        self.assertFalse(version_ok(BIGINT_MAX + 1))
        self.assertTrue(int_ok(BIGINT_MAX))
        self.assertFalse(int_ok(BIGINT_MAX + 1))
        with self.assertRaises(HTTPException) as ex:
            check_version({"version": 1}, BIGINT_MAX + 1)
        self.assertEqual(ex.exception.status_code, 422)

    def test_sources_reject_author_and_unknown_kind(self):
        author = uuid4()
        sources = parse_sources([{"url": "https://example.test/guide", "label": "Guide"}], author)
        self.assertEqual(sources[0]["source_kind"], "external_link")
        self.assertEqual(sources[0]["author_id"], str(author))
        for item in (
            {"url": "https://example.test/guide", "author_id": str(author)},
            {"url": "javascript:alert(1)"},
            {"url": "https://example.test/guide", "source_kind": "owner_instruction"},
        ):
            with self.subTest(item=item), self.assertRaises(HTTPException):
                parse_sources([item], author)


class ProjectDtoTests(unittest.TestCase):
    def test_project_context_section_and_revision_dtos(self):
        now = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)
        project_id, author = uuid4(), uuid4()
        project = project_dto(
            {
                "id": project_id,
                "name": "Учёба",
                "goal": "Диплом",
                "description_md": "Текст",
                "status": "active",
                "due_date": None,
                "due_at": now,
                "due_timezone": None,
                "version": 2,
                "current_context_revision": 3,
                "created_at": now,
                "updated_at": now,
            }
        )
        self.assertEqual(project["id"], str(project_id))
        self.assertEqual(project["due"], {"kind": "datetime", "at": now.isoformat()})
        self.assertEqual(project["task_counts"], {"total": 0, "done": 0, "open": 0})
        context = context_dto(
            {
                "project_id": project_id,
                "revision": 3,
                "author_id": author,
                "created_at": now,
                "markdown": "Инструкции",
                "sources": [],
            }
        )
        self.assertEqual(context["version"], 3)
        self.assertEqual(context["content_md"], "Инструкции")
        section = section_dto(
            {
                "id": uuid4(),
                "project_id": project_id,
                "name": "Диплом",
                "sort_order": 2,
                "version": 1,
            }
        )
        self.assertEqual(section["position"], 2)
        meta = revision_meta_dto({"revision": 3, "author_id": author, "created_at": now})
        self.assertEqual(set(meta), {"version", "author_id", "created_at"})
        self.assertEqual(meta["author_id"], str(author))


if __name__ == "__main__":
    unittest.main()
