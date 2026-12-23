"""Consume jobs, publish dates, then acknowledge. Nothing is written to a database."""

import asyncio
import json
import logging

import aio_pika

from axis_worker.messages import expanded_message, validate_job
from axis_worker.metrics import note_error, note_retry

log = logging.getLogger("axis.worker")
RETRY_SLOTS = {1: "15", 2: "60", 3: "300"}


def retry_key(attempt):
    slot = RETRY_SLOTS.get(attempt)
    if slot is None:
        return "jobs.dlq"
    return "jobs." + slot


def _attempt(headers):
    if not headers:
        return 0
    try:
        return int(headers.get("x-axis-attempt", 0))
    except (TypeError, ValueError):
        return 99


async def _republish(exchange, incoming, attempt):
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
        routing_key=retry_key(attempt),
        mandatory=True,
    )


async def _handle(incoming, results, retry):
    attempt = _attempt(incoming.headers) + 1
    try:
        document = json.loads(incoming.body.decode())
        validate_job(document)
        body = expanded_message(document)
        await results.publish(
            aio_pika.Message(
                json.dumps(body).encode(),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                message_id=body["event_id"],
            ),
            routing_key="series.expanded",
            mandatory=True,
        )
        await incoming.ack()
    except (ValueError, KeyError, json.JSONDecodeError, UnicodeError):
        note_error("invalid")
        await _republish(retry, incoming, 99)
        await incoming.ack()
    except Exception:
        log.warning("series job failed")
        note_retry("job")
        try:
            await _republish(retry, incoming, attempt)
            await incoming.ack()
        except Exception:
            note_error("republish")
            await incoming.reject(requeue=True)


async def _session(connection):
    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
    await channel.set_qos(prefetch_count=8)
    jobs = await channel.declare_queue("jobs", durable=True, passive=True)
    results = await channel.declare_exchange(
        "axis.results", aio_pika.ExchangeType.DIRECT, durable=True, passive=True
    )
    retry = await channel.declare_exchange(
        "axis.retry", aio_pika.ExchangeType.DIRECT, durable=True, passive=True
    )
    async with jobs.iterator() as iterator:
        async for incoming in iterator:
            await _handle(incoming, results, retry)


async def consume(connection):
    while not connection.is_closed:
        try:
            await _session(connection)
        except asyncio.CancelledError:
            raise
        except Exception:
            note_retry("session")
            log.warning("series consumer retry")
            await asyncio.sleep(2)
