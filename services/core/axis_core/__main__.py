import asyncio
import ssl

import uvicorn

from axis_core.app import internal_app, public_app
from axis_core.metrics import serve


async def main():
    common = dict(
        host="0.0.0.0",
        ssl_certfile="/run/axis/tls.crt",
        ssl_keyfile="/run/axis/tls.key",
        access_log=False,
    )
    public = uvicorn.Server(uvicorn.Config(public_app, port=8445, **common))
    internal = uvicorn.Server(
        uvicorn.Config(
            internal_app,
            port=8446,
            ssl_ca_certs="/run/axis/client-ca.crt",
            ssl_cert_reqs=ssl.CERT_REQUIRED,
            **common,
        )
    )
    # A failure or shutdown of any listener terminates the whole process.
    tasks = [asyncio.create_task(server.serve()) for server in (public, internal)]
    metrics = asyncio.create_task(serve())
    tasks.append(metrics)
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        public.should_exit = internal.should_exit = True
        metrics.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
