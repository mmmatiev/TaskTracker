import unittest
from uuid import uuid4

from axis_core.tasks import (
    archive_targets,
    is_live,
    membership_parents,
    restore_ready,
    trash_targets,
)


def node(**fields):
    row = {
        "id": uuid4(),
        "parent_id": None,
        "archived_at": None,
        "deleted_at": None,
        "version": 1,
    }
    row.update(fields)
    return row


class TreeInvariantTests(unittest.TestCase):
    def test_membership_parents_cover_moves_and_roots(self):
        old_parent, new_parent = uuid4(), uuid4()
        self.assertEqual(membership_parents(old_parent, old_parent), [])
        self.assertEqual(membership_parents(None, None), [])
        self.assertEqual(membership_parents(old_parent, None), [old_parent])
        self.assertEqual(membership_parents(None, new_parent), [new_parent])
        self.assertEqual(membership_parents(old_parent, new_parent), [old_parent, new_parent])

    def test_archive_and_trash_select_live_subtree_members(self):
        live = node()
        archived = node(archived_at="archived")
        trashed = node(deleted_at="trashed")
        tree = [live, archived, trashed]
        self.assertEqual(archive_targets(tree), [live])
        self.assertEqual(trash_targets(tree), [live, archived])
        self.assertTrue(is_live(live))
        self.assertFalse(is_live(archived))
        self.assertFalse(is_live(trashed))

    def test_restore_requires_live_parent(self):
        parent = node()
        child = node(parent_id=parent["id"], archived_at="archived")
        self.assertTrue(restore_ready(node(archived_at="archived"), None))
        self.assertTrue(restore_ready(child, parent))
        self.assertFalse(restore_ready(child, node(archived_at="archived")))
        self.assertFalse(restore_ready(child, node(deleted_at="trashed")))
        self.assertFalse(restore_ready(parent, None))
        self.assertFalse(restore_ready(child, None))
