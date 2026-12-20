import asyncio
import logging
import ssl
from pathlib import Path

import aio_pika


async def main():
    password = Path("/run/axis/rabbitmq.password").read_text().rstrip("\n")
    context = ssl.create_default_context(cafile="/run/axis/ca.crt")
    connection = await aio_pika.connect_robust(
        host="rabbitmq",
        port=5671,
        login="axis_worker",
        password=password,
        virtualhost="axis",
        ssl=True,
        ssl_context=context,
        fail_fast="0",
    )

    async def health(_reader, writer):
        writer.write(b"OK" if connection.connected.is_set() and not connection.is_closed else b"NO")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(health, "127.0.0.1", 8765)
    try:
        async with server:
            await server.serve_forever()
    finally:
        await connection.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
