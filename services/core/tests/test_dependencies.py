import unittest
from unittest.mock import AsyncMock, patch

from axis_core.dependencies import status


class DependencyStatusTests(unittest.IsolatedAsyncioTestCase):
    async def test_states(self):
        for available, expected in [
            ((True, True, True), "ready"),
            ((True, False, True), "degraded"),
            ((False, True, True), "not_ready"),
        ]:
            mocks = [AsyncMock(side_effect=None if ok else OSError("offline")) for ok in available]
            with (
                patch("axis_core.dependencies.postgres", mocks[0]),
                patch("axis_core.dependencies.redis_check", mocks[1]),
                patch("axis_core.dependencies.rabbitmq", mocks[2]),
            ):
                result = await status()
            self.assertEqual(result["status"], expected)
            self.assertEqual(list(result["dependencies"].values()), list(available))
