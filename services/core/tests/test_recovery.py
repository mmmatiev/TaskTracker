import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from axis_core import cache, recovery


class FakeConn:
    def __init__(self, **state):
        self.workspace = {
            "id": uuid4(),
            "recovery_pending": state.get("recovery_pending", False),
            "agents_suspended": state.get("agents_suspended", False),
        }
        self.live_tokens = state.get("live_tokens", 1)
        self.live_sessions = state.get("live_sessions", 1)
        self.mcp_contexts = state.get("mcp_contexts", 1)
        self.active_agents = state.get("active_agents", 1)
        self.owner_id = uuid4()
        self.statements = []
        self._row = None

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        self.statements.append(text)
        if "FROM workspace" in text and "agents_suspended" in text:
            self._row = dict(self.workspace)
        elif "FROM workspace" in text:
            self._row = {"id": self.workspace["id"]}
        elif "FROM owner_credential" in text:
            self._row = {"user_id": self.owner_id}
        elif "FROM agent_token" in text and "count(*)" in text:
            self._row = {"n": self.live_tokens}
        elif "FROM user_session" in text and "count(*)" in text:
            self._row = {"n": self.live_sessions}
        elif "FROM mcp_auth_context" in text and "count(*)" in text:
            self._row = {"n": self.mcp_contexts}
        elif "FROM app_user" in text and "count(*)" in text:
            self._row = {"n": self.active_agents}
        else:
            self._row = None
            if text.startswith("UPDATE workspace SET agents_suspended=true"):
                self.workspace["agents_suspended"] = True
                self.workspace["recovery_pending"] = True
            elif text.startswith("UPDATE app_user SET state='suspended'"):
                self.active_agents = 0
            elif text.startswith("UPDATE agent_token SET revoked_at"):
                self.live_tokens = 0
            elif text.startswith("UPDATE user_session SET revoked_at"):
                self.live_sessions = 0
            elif text.startswith("DELETE FROM mcp_auth_context"):
                self.mcp_contexts = 0
        return self

    def fetchone(self):
        return self._row


class CacheDropTests(unittest.TestCase):
    def test_drop_removes_axis_keys_without_flushing_redis(self):
        client = Mock()
        client.scan_iter.return_value = ["axis:v1:old:ws:task:1:v1", "axis:v1:old:ws:project:1:v1"]
        client.delete.return_value = 1
        with patch("axis_core.cache._client", return_value=client):
            self.assertEqual(cache.drop(), 2)
        client.scan_iter.assert_called_once_with(match="axis:v1:*", count=200)
        self.assertEqual(client.delete.call_count, 2)
        client.flushdb.assert_not_called()
        client.flushall.assert_not_called()


class RecoverySqlTests(unittest.TestCase):
    def test_quarantine_pauses_agents_and_clears_credentials(self):
        conn = FakeConn()
        with patch("axis_core.owner.password_hash", return_value="hash") as reset:
            state = recovery.quarantine_db(conn, "replacement-password")
        reset.assert_called_once_with("replacement-password")
        self.assertTrue(state["agents_suspended"])
        self.assertEqual(state["live_tokens"], 0)
        self.assertEqual(state["live_sessions"], 0)
        self.assertEqual(state["mcp_contexts"], 0)
        self.assertEqual(state["active_agents"], 0)
        joined = " ".join(conn.statements)
        self.assertIn("DELETE FROM mcp_auth_context", joined)
        self.assertIn("recovery_quarantine", joined)
        self.assertNotIn("FLUSH", joined)

    def test_quarantine_requires_workspace(self):
        conn = FakeConn()
        conn.execute = lambda sql, params=None: conn
        conn.fetchone = lambda: None
        with self.assertRaises(ValueError):
            recovery.quarantine_db(conn, "replacement-password")

    def test_readmit_requires_completed_quarantine(self):
        with self.assertRaises(ValueError):
            recovery.readmit_db(FakeConn())
        state = recovery.readmit_db(
            FakeConn(
                agents_suspended=True,
                recovery_pending=True,
                live_tokens=0,
                live_sessions=0,
                mcp_contexts=0,
                active_agents=0,
            )
        )
        self.assertTrue(state["agents_suspended"])
        self.assertEqual(state["active_agents"], 0)

    def test_readmit_keeps_agents_paused(self):
        conn = FakeConn(
            agents_suspended=True,
            recovery_pending=True,
            live_tokens=0,
            live_sessions=0,
            mcp_contexts=0,
            active_agents=0,
        )
        recovery.readmit_db(conn)
        self.assertTrue(any("recovery_readmitted" in sql for sql in conn.statements))
        self.assertFalse(any("agents_suspended=false" in sql for sql in conn.statements))
        self.assertFalse(any("SET state='active'" in sql for sql in conn.statements))


if __name__ == "__main__":
    unittest.main()
