import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from axis_worker.__main__ import main


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_connects_with_worker_identity_and_tls(self):
        connection = Mock(close=AsyncMock())
        connect = AsyncMock(return_value=connection)
        with (
            patch("axis_worker.__main__.Path.read_text", return_value="secret\n"),
            patch("axis_worker.__main__.ssl.create_default_context") as context,
            patch("axis_worker.__main__.aio_pika.connect_robust", connect),
            patch(
                "axis_worker.__main__.asyncio.start_server", new_callable=AsyncMock
            ) as start_server,
        ):
            server = start_server.return_value
            server.__aenter__.return_value = server

            async def block():
                await asyncio.Future()

            server.serve_forever = AsyncMock(side_effect=block)
            task = asyncio.create_task(main())
            await asyncio.sleep(0)
            connect.assert_awaited_once_with(
                host="rabbitmq",
                port=5671,
                login="axis_worker",
                password="secret",
                virtualhost="axis",
                ssl=True,
                ssl_context=context.return_value,
                fail_fast="0",
            )
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            connection.close.assert_awaited_once()
