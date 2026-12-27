import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException

from axis_core import agent_auth, tokens


class FakeConn:
    def __init__(self):
        self.now = datetime.now(timezone.utc)
        self.workspace = {
            "id": uuid4(),
            "access_revision": 1,
            "agents_suspended": False,
            "owner_id": uuid4(),
        }
        self.users = {}
        self.tokens = {}
        self.contexts = []
        self.locks = []
        self._row = None

    def add_agent(self, secret, role="executor", state="active"):
        user_id, token_id = uuid4(), uuid4()
        self.users[user_id] = {
            "id": user_id,
            "workspace_id": self.workspace["id"],
            "role": role,
            "state": state,
            "owner_id": self.workspace["owner_id"],
        }
        self.tokens[token_id] = {
            "id": token_id,
            "user_id": user_id,
            "workspace_id": self.workspace["id"],
            "secret_verifier": tokens.verifier(secret),
            "revoked_at": None,
            "expires_at": None,
        }
        return user_id, token_id

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        params = params or ()
        self._row = None
        if "FOR UPDATE" in text or "FOR SHARE" in text:
            self.locks.append("FOR UPDATE" if "FOR UPDATE" in text else "FOR SHARE")
            self._row = {"id": self.workspace["id"]}
        elif "FROM agent_token t JOIN app_user u" in text:
            self._row = self._authenticate(params[0])
        elif "FROM app_user u JOIN workspace w" in text:
            user = self.users.get(params[0])
            if user:
                self._row = dict(user, agents_suspended=self.workspace["agents_suspended"])
        elif "SELECT access_revision, agents_suspended FROM workspace" in text:
            self._row = {
                "access_revision": self.workspace["access_revision"],
                "agents_suspended": self.workspace["agents_suspended"],
            }
        elif "FROM agent_token" in text and "secret_verifier IS NOT NULL" in text:
            token = self.tokens.get(params[0])
            if (
                token
                and token["user_id"] == params[1]
                and token["workspace_id"] == params[2]
                and token["revoked_at"] is None
                and token["secret_verifier"]
                and (token["expires_at"] is None or token["expires_at"] > self.now)
            ):
                self._row = {"id": token["id"], "secret_verifier": token["secret_verifier"]}
        elif text.startswith("DELETE FROM mcp_auth_context"):
            self.contexts = [
                row
                for row in self.contexts
                if not (row["user_id"] == params[0] and row["expires_at"] <= self.now)
            ]
        elif text.startswith("INSERT INTO mcp_auth_context"):
            expires_at = self.now + timedelta(seconds=60)
            self.contexts.append(
                {
                    "id": params[0],
                    "workspace_id": params[1],
                    "token_id": params[2],
                    "user_id": params[3],
                    "context_verifier": params[4],
                    "service_identity": params[5],
                    "requested_operation": params[6],
                    "expires_at": expires_at,
                }
            )
            self._row = {"expires_at": expires_at}
        elif "FROM mcp_auth_context WHERE context_verifier=%s" in text:
            for row in self.contexts:
                if row["context_verifier"] == params[0] and row["expires_at"] > self.now:
                    self._row = row
                    break
        return self

    def fetchone(self):
        return self._row

    def _authenticate(self, verifier):
        for token in self.tokens.values():
            if token["secret_verifier"] != verifier:
                continue
            if token["expires_at"] is not None and token["expires_at"] <= self.now:
                continue
            user = self.users[token["user_id"]]
            return {
                "user_id": user["id"],
                "workspace_id": user["workspace_id"],
                "role": user["role"],
                "state": user["state"],
                "token_id": token["id"],
                "agents_suspended": self.workspace["agents_suspended"],
                "revoked_at": token["revoked_at"],
                "expires_at": token["expires_at"],
            }
        return None


class AgentAuthTests(unittest.TestCase):
    def setUp(self):
        self.conn = FakeConn()
        self.secret = "agent-secret-one"
        self.user_id, self.token_id = self.conn.add_agent(self.secret)

    def test_issue_and_resolve_bind_operation_and_revision(self):
        raw, expires_at, actor = agent_auth.issue(self.conn, self.secret, "get_task")
        self.assertEqual(actor["id"], self.user_id)
        self.assertEqual(actor["access_revision"], 1)
        self.assertEqual(actor["role"], "executor")
        self.assertGreater(expires_at, self.conn.now)
        self.assertLessEqual(expires_at, self.conn.now + timedelta(seconds=60))
        stored = self.conn.contexts[0]
        self.assertEqual(stored["context_verifier"], tokens.verifier(raw))
        self.assertNotEqual(stored["context_verifier"], raw)
        self.assertEqual(stored["service_identity"], "mcp:1")
        self.assertEqual(stored["requested_operation"], "get_task")
        self.assertEqual(stored["token_id"], self.token_id)
        resolved, cursor_secret = agent_auth.resolve(self.conn, raw, "get_task", False)
        self.assertEqual(resolved["id"], self.user_id)
        self.assertEqual(resolved["access_revision"], 1)
        self.assertTrue(cursor_secret)
        self.assertEqual(self.conn.locks, ["FOR SHARE", "FOR SHARE"])

    def test_concurrent_contexts_stay_valid(self):
        first, _, _ = agent_auth.issue(self.conn, self.secret, "get_my_tasks")
        second, _, _ = agent_auth.issue(self.conn, self.secret, "get_my_tasks")
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.conn.contexts), 2)
        actor_a, secret_a = agent_auth.resolve(self.conn, first, "get_my_tasks", False)
        actor_b, secret_b = agent_auth.resolve(self.conn, second, "get_my_tasks", False)
        self.assertEqual(actor_a["id"], actor_b["id"])
        self.assertEqual(secret_a, secret_b)

    def test_write_locks_workspace_for_update(self):
        raw, _, _ = agent_auth.issue(self.conn, self.secret, "submit_result")
        self.conn.locks.clear()
        agent_auth.resolve(self.conn, raw, "submit_result", True)
        self.assertEqual(self.conn.locks, ["FOR UPDATE"])

    def test_wrong_operation_and_expired_context_are_rejected(self):
        raw, _, _ = agent_auth.issue(self.conn, self.secret, "initialize")
        with self.assertRaises(HTTPException) as mismatch:
            agent_auth.resolve(self.conn, raw, "get_task", False)
        self.assertEqual(mismatch.exception.status_code, 401)
        self.conn.contexts[0]["expires_at"] = self.conn.now - timedelta(seconds=1)
        with self.assertRaises(HTTPException) as expired:
            agent_auth.resolve(self.conn, raw, "initialize", False)
        self.assertEqual(expired.exception.status_code, 401)

    def test_revocation_pause_and_revision_invalidate_context(self):
        raw, _, _ = agent_auth.issue(self.conn, self.secret, "list_tools")
        self.conn.tokens[self.token_id]["revoked_at"] = self.conn.now
        self.conn.tokens[self.token_id]["secret_verifier"] = None
        with self.assertRaises(HTTPException) as revoked:
            agent_auth.resolve(self.conn, raw, "list_tools", False)
        self.assertEqual(revoked.exception.status_code, 401)

        self.conn = FakeConn()
        self.user_id, self.token_id = self.conn.add_agent(self.secret)
        raw, _, _ = agent_auth.issue(self.conn, self.secret, "list_tools")
        self.conn.users[self.user_id]["state"] = "suspended"
        with self.assertRaises(HTTPException) as paused:
            agent_auth.resolve(self.conn, raw, "list_tools", False)
        self.assertEqual(paused.exception.status_code, 403)

        self.conn.users[self.user_id]["state"] = "active"
        self.conn.workspace["agents_suspended"] = True
        with self.assertRaises(HTTPException) as workspace:
            agent_auth.resolve(self.conn, raw, "list_tools", False)
        self.assertEqual(workspace.exception.status_code, 403)

        self.conn.workspace["agents_suspended"] = False
        self.conn.workspace["access_revision"] = 2
        with self.assertRaises(HTTPException) as revision:
            agent_auth.resolve(self.conn, raw, "list_tools", False)
        self.assertEqual(revision.exception.status_code, 401)

    def test_cursor_secret_tracks_token_and_revision_only(self):
        raw, _, _ = agent_auth.issue(self.conn, self.secret, "search")
        _, first = agent_auth.resolve(self.conn, raw, "search", False)
        _, again = agent_auth.resolve(self.conn, raw, "search", False)
        self.assertEqual(first, again)

        self.conn.workspace["access_revision"] = 2
        raw2, _, actor = agent_auth.issue(self.conn, self.secret, "search")
        _, rotated_revision = agent_auth.resolve(self.conn, raw2, "search", False)
        self.assertEqual(actor["access_revision"], 2)
        self.assertNotEqual(first, rotated_revision)

        self.conn.tokens[self.token_id]["revoked_at"] = self.conn.now
        self.conn.tokens[self.token_id]["secret_verifier"] = None
        _, new_token = self.conn.add_agent("agent-secret-two")
        raw3, _, _ = agent_auth.issue(self.conn, "agent-secret-two", "search")
        _, rotated_token = agent_auth.resolve(self.conn, raw3, "search", False)
        self.assertNotEqual(new_token, self.token_id)
        self.assertNotEqual(rotated_revision, rotated_token)

    def test_issue_rejects_bad_secret_pause_and_empty_operation(self):
        with self.assertRaises(HTTPException) as bad:
            agent_auth.issue(self.conn, "wrong-secret", "ping")
        self.assertEqual(bad.exception.status_code, 401)
        with self.assertRaises(HTTPException) as empty:
            agent_auth.issue(self.conn, self.secret, "")
        self.assertEqual(empty.exception.status_code, 422)
        self.conn.workspace["agents_suspended"] = True
        with self.assertRaises(HTTPException) as paused:
            agent_auth.issue(self.conn, self.secret, "ping")
        self.assertEqual(paused.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
