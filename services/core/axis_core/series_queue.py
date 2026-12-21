"""Publish series.expand from the outbox and apply series.expanded.

The worker never sees PostgreSQL. Core keeps the transactional outbox and the
inbox deduplication key, which is the original job id (the result's causation_id).
"""

import asyncio
import json
import logging
import random
import uuid
from datetime import datetime, timezone

import aio_pika

from axis_core import db
from axis_core.dependencies import password, tls_context
from axis_core.series_apply import accept_result, enqueue_horizon
from axis_core.series_rules import envelope

log = logging.getLogger("axis.series")
RETRY_SLOTS = {1: "15", 2: "60", 3: "300"}


def backoff_seconds(attempts):
    base = {1: 5, 2: 15, 3: 60}.get(attempts, 300)
    spread = max(1, base // 5)
    return base + random.randint(-spread, spread)


def retry_key(prefix, attempt):
    slot = RETRY_SLOTS.get(attempt)
    if slot is None:
        return prefix + ".dlq"
    return prefix + "." + slot


def attempt_count(headers):
    if not headers:
        return 0
    raw = headers.get("x-axis-attempt", 0)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 99


async def _connect():
    return await aio_pika.connect_robust(
        host="rabbitmq",
        port=5671,
        login="axis_core",
        password=password("rabbitmq"),
        virtualhost="axis",
        ssl=True,
        ssl_context=tls_context(),
    )


def _lease(conn):
    rows = conn.execute(
        """SELECT id, payload, routing_key, correlation_id, causation_id, occurred_at, delivery_attempts
           FROM outbox_event
           WHERE routing_key='series.expand' AND (
             (status='pending' AND next_attempt_at<=now()) OR
             (status='leased' AND lease_until<=now())
           )
           ORDER BY next_attempt_at, occurred_at, id
           LIMIT 8
           FOR UPDATE SKIP LOCKED"""
    ).fetchall()
    leased = []
    for row in rows:
        lease_id = uuid.uuid4()
        attempts = row["delivery_attempts"] + 1
        conn.execute(
            """UPDATE outbox_event
               SET status='leased', lease_id=%s, lease_until=now()+interval '30 seconds',
                   delivery_attempts=%s
               WHERE id=%s""",
            (lease_id, attempts, row["id"]),
        )
        leased.append(
            {
                "id": row["id"],
                "lease_id": lease_id,
                "attempts": attempts,
                "payload": row["payload"],
                "correlation_id": row["correlation_id"],
                "causation_id": row["causation_id"],
                "occurred_at": row["occurred_at"],
            }
        )
    return leased


def _release(conn, item, code):
    delay = backoff_seconds(item["attempts"])
    conn.execute(
        """UPDATE outbox_event
           SET status='pending', lease_id=NULL, lease_until=NULL, last_error_code=%s,
               next_attempt_at=now() + make_interval(secs => %s)
           WHERE id=%s AND lease_id=%s""",
        (code, delay, item["id"], item["lease_id"]),
    )


def _sent(conn, item):
    conn.execute(
        """UPDATE outbox_event
           SET status='sent', sent_at=now(), lease_id=NULL, lease_until=NULL, last_error_code=NULL
           WHERE id=%s AND lease_id=%s AND status='leased'""",
        (item["id"], item["lease_id"]),
    )


def _body(item):
    occurred = item["occurred_at"]
    if not isinstance(occurred, datetime):
        occurred = datetime.now(timezone.utc)
    return envelope(
        "series.expand",
        item["id"],
        item["correlation_id"],
        item["causation_id"],
        item["payload"],
        occurred,
    )


async def relay_loop(stop):
    connection = await _connect()
    try:
        channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
        exchange = await channel.declare_exchange(
            "axis.jobs", aio_pika.ExchangeType.DIRECT, durable=True, passive=True
        )
        while not stop.is_set():
            with db.connection() as conn:
                batch = _lease(conn)
            if not batch:
                try:
                    await asyncio.wait_for(stop.wait(), 1)
                except asyncio.TimeoutError:
                    continue
                break
            for item in batch:
                try:
                    await exchange.publish(
                        aio_pika.Message(
                            json.dumps(_body(item)).encode(),
                            content_type="application/json",
                            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                            message_id=str(item["id"]),
                        ),
                        routing_key="series.expand",
                        mandatory=True,
                    )
                    with db.connection() as conn:
                        _sent(conn, item)
                except Exception:
                    log.warning("series expand publish failed")
                    with db.connection() as conn:
                        _release(conn, item, "PUBLISH")
    finally:
        await connection.close()


def _apply(document):
    with db.connection() as conn:
        return accept_result(conn, document)


async def _republish(exchange, incoming, prefix, attempt):
    key = retry_key(prefix, attempt)
    headers = dict(incoming.headers or {})
    headers["x-axis-attempt"] = attempt
    await exchange.publish(
        aio_pika.Message(
            incoming.body,
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            headers=headers,
            message_id=incoming.message_id,
        ),
        routing_key=key,
        mandatory=True,
    )


async def result_loop(stop):
    connection = await _connect()
    try:
        channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
        await channel.set_qos(prefetch_count=8)
        queue = await channel.declare_queue("results", durable=True, passive=True)
        retry = await channel.declare_exchange(
            "axis.retry", aio_pika.ExchangeType.DIRECT, durable=True, passive=True
        )
        async with queue.iterator() as iterator:
            async for incoming in iterator:
                if stop.is_set():
                    await incoming.reject(requeue=True)
                    break
                attempt = attempt_count(incoming.headers) + 1
                try:
                    document = json.loads(incoming.body.decode())
                    if not isinstance(document, dict) or document.get("type") != "series.expanded":
                        raise ValueError("schema")
                    await asyncio.to_thread(_apply, document)
                    await incoming.ack()
                except (ValueError, KeyError, json.JSONDecodeError):
                    await _republish(retry, incoming, "results", 99)
                    await incoming.ack()
                except Exception:
                    log.warning("series result apply failed")
                    try:
                        await _republish(retry, incoming, "results", attempt)
                        await incoming.ack()
                    except Exception:
                        await incoming.reject(requeue=True)
    finally:
        await connection.close()


async def horizon_loop(stop):
    while not stop.is_set():
        try:
            await asyncio.to_thread(_horizon)
        except Exception:
            log.warning("series horizon failed")
        try:
            await asyncio.wait_for(stop.wait(), 60)
            break
        except asyncio.TimeoutError:
            continue


def _horizon():
    with db.connection() as conn:
        enqueue_horizon(conn)


async def serve(stop):
    """Run until `stop` is set. A broker outage retries without dropping the API."""
    await asyncio.gather(
        _guard(relay_loop, stop),
        _guard(result_loop, stop),
        _guard(horizon_loop, stop),
    )


async def _guard(fn, stop):
    while not stop.is_set():
        try:
            await fn(stop)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("%s retry", fn.__name__)
        if stop.is_set():
            return
        try:
            await asyncio.wait_for(stop.wait(), 5)
            return
        except asyncio.TimeoutError:
            continue
