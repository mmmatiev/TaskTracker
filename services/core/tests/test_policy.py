import unittest

from axis_core.policy import allowed


class PolicyTests(unittest.TestCase):
    def grant(self, permission, effect, kind, value):
        return {"permission": permission, "effect": effect, "scope": {"type": kind, "id": value}}

    def test_explicit_deny_overrides_project_allow(self):
        grants = [
            self.grant("read_task", "allow", "project", "p"),
            self.grant("read_task", "deny", "task", "t"),
        ]
        self.assertFalse(
            allowed(grants, "read_task", workspace_id="w", project_id="p", task_id="t")
        )
        self.assertTrue(
            allowed(grants, "read_task", workspace_id="w", project_id="p", task_id="other")
        )

    def test_terms_are_independent(self):
        grants = [
            self.grant("read_task", "allow", "project", "p"),
            self.grant("read_terms", "deny", "task", "t"),
        ]
        self.assertFalse(
            allowed(grants, "read_terms", workspace_id="w", project_id="p", task_id="t")
        )
        grants = [
            self.grant("read_task", "deny", "task", "t"),
            self.grant("read_terms", "allow", "task", "t"),
        ]
        self.assertTrue(allowed(grants, "read_terms", workspace_id="w", task_id="t", personal=True))
        self.assertFalse(allowed(grants, "read_task", workspace_id="w", task_id="t", personal=True))

    def test_assignment_alone_does_not_grant_terms(self):
        self.assertFalse(
            allowed([], "read_terms", workspace_id="w", task_id="t", assigned=True, role="executor")
        )

    def test_workspace_create_does_not_open_project(self):
        grants = [self.grant("create_task", "allow", "workspace", "w")]
        self.assertTrue(allowed(grants, "create_task", workspace_id="w"))
        self.assertFalse(allowed(grants, "create_task", workspace_id="w", project_id="p"))

    def test_personal_terms_not_inherited_from_card(self):
        grants = [self.grant("read_task", "allow", "task", "t")]
        self.assertFalse(
            allowed(grants, "read_terms", workspace_id="w", task_id="t", personal=True)
        )

    def test_no_access_by_default(self):
        self.assertFalse(allowed([], "create_task", workspace_id="w"))
        self.assertFalse(allowed([], "read_busy", workspace_id="w", participant_id="owner"))
        self.assertFalse(allowed([], "admin", workspace_id="w"))

    def test_role_and_grants_must_allow_the_whole_change(self):
        terms = [self.grant("read_terms", "allow", "task", "t")]
        scope = dict(workspace_id="w", task_id="t", assigned=True)
        self.assertTrue(allowed(terms, "report_progress", role="executor", **scope))
        self.assertFalse(allowed(terms, "report_progress", role="viewer", **scope))
        self.assertFalse(
            all(
                allowed(terms, p, role="executor", **scope)
                for p in ["report_progress", "change_due"]
            )
        )
        for permission in ["change_due", "assign_task"]:
            rule = self.grant(permission, "allow", "task", "t")
            self.assertFalse(allowed([rule], permission, **scope))
            self.assertTrue(
                allowed([rule, self.grant("read_task", "allow", "task", "t")], permission, **scope)
            )

    def test_grant_scope_matrix(self):
        from axis_core.policy import SCOPES

        for perm, kinds in SCOPES.items():
            for kind in kinds:
                with self.subTest(permission=perm, kind=kind):
                    rules = [self.grant(perm, "allow", kind, "object")]
                    if perm in ("change_due", "assign_task"):
                        rules.append(self.grant("read_task", "allow", kind, "object"))
                    scope = {"workspace_id": "w", kind + "_id": "object"}
                    self.assertTrue(allowed(rules, perm, **scope))
                    scope[kind + "_id"] = "other"
                    self.assertFalse(allowed(rules, perm, **scope))
