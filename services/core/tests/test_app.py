import os
import unittest
from unittest.mock import patch

from axis_core.app import hello, internal_app, live, public_app, ready
from fastapi import HTTPException


class BootstrapTests(unittest.IsolatedAsyncioTestCase):
    async def test_health(self):
        self.assertEqual(await live(), {"status": "live"})
        with patch("axis_core.app.status", return_value={"status": "not_ready"}):
            self.assertEqual((await ready()).status_code, 503)

    async def test_demo_profiles(self):
        for profile in ("local", "defense"):
            with patch.dict(os.environ, {"AXIS_PROFILE": profile}):
                self.assertEqual(await hello(), {"message": "hello-world"})
        with patch.dict(os.environ, {"AXIS_PROFILE": "daily"}):
            with self.assertRaises(HTTPException) as error:
                await hello()
            self.assertEqual(error.exception.status_code, 404)

    def test_listener_routes_are_separate(self):
        self.assertEqual(
            {r.path for r in internal_app.routes},
            {"/internal/v1/auth/agent-context", "/internal/v1/commands/{operation}"},
        )
        self.assertFalse(any(r.path.startswith("/internal/") for r in public_app.routes))


if __name__ == "__main__":
    unittest.main()
