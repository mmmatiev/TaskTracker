import unittest
from uuid import uuid4

from fastapi import HTTPException

from axis_core.tasks import (
    decode_preview,
    encode_preview,
    parse_plan_date,
    tree_digest,
    validate_create,
    validate_patch,
)


class TaskTests(unittest.TestCase):
    def invalid(self, fn, value):
        with self.assertRaises(HTTPException) as error:
            fn(value)
        self.assertEqual(error.exception.status_code, 422)

    def test_create_and_parent_version(self):
        validate_create({"title": "Диплом"})
        child = {"title": "План", "parent_id": str(uuid4())}
        self.invalid(validate_create, child)
        self.invalid(validate_create, dict(child, expected_parent_version=True))
        validate_create(dict(child, expected_parent_version=1))

    def test_patch_fields(self):
        for value in (None, [], {}, "P0", "P5", 1, True):
            self.invalid(validate_patch, {"priority": value})
        for key in ("parent_id", "section_id", "project_id", "created_by", "version", "status"):
            self.invalid(validate_patch, {key: None})
        validate_patch({"priority": "P4", "due": None})

    def test_plan_date(self):
        self.assertEqual(parse_plan_date("2028-02-29").isoformat(), "2028-02-29")
        for value in ("2027-02-29", "20280229", "2028-02-29T11:00:00Z", 5):
            self.invalid(parse_plan_date, value)

    def test_large_move_preview_tracks_descendant_changes(self):
        tree = [{"id": str(uuid4()), "version": 1} for _ in range(500)]
        snapshot = {"tree_digest": tree_digest(tree)}
        session = str(uuid4())
        token = encode_preview(snapshot, session)
        self.assertEqual(decode_preview(token, session), snapshot)
        tree[-1]["version"] += 1
        self.assertNotEqual(tree_digest(tree), snapshot["tree_digest"])
        self.assertNotEqual(tree_digest(tree[:-1]), snapshot["tree_digest"])
