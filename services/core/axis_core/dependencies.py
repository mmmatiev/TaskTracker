import asyncio
import ssl
from pathlib import Path

import aio_pika
import psycopg
import redis.asyncio as redis


def password(name):
    return Path("/run/axis/" + name + ".password").read_text().rstrip("\n")


def tls_context():
    return ssl.create_default_context(cafile="/run/axis/ca.crt")


async def postgres():
    async with await psycopg.AsyncConnection.connect(
        host="postgres",
        dbname="axis",
        user="axis_core",
        password=password("postgres"),
        sslmode="verify-full",
        sslrootcert="/run/axis/ca.crt",
        connect_timeout=3,
    ) as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT 1 FROM workspace WHERE recovery_pending")
            if await cur.fetchone():
                raise RuntimeError("Database awaiting readmission")


async def redis_check():
    client = redis.Redis(
        host="redis",
        port=6379,
        username="default",
        password=password("redis"),
        ssl=True,
        ssl_ca_certs="/run/axis/ca.crt",
        ssl_cert_reqs="required",
        ssl_check_hostname=True,
    )
    try:
        await client.ping()
    finally:
        await client.aclose()


async def rabbitmq():
    conn = await aio_pika.connect(
        host="rabbitmq",
        port=5671,
        login="axis_core",
        password=password("rabbitmq"),
        virtualhost="axis",
        ssl=True,
        ssl_context=tls_context(),
    )
    await conn.close()


async def status():
    async def probe(fn):
        try:
            await asyncio.wait_for(fn(), timeout=4)
            return True
        except Exception:
            return False

    results = await asyncio.gather(*(probe(fn) for fn in (postgres, redis_check, rabbitmq)))
    dependencies = dict(zip(("postgres", "redis", "rabbitmq"), results))
    state = "not_ready" if not results[0] else ("ready" if all(results) else "degraded")
    return {"status": state, "dependencies": dependencies}
