"""AMQP topology, publisher confirms and reconnection."""

import json
import logging
import os
import threading
from contextlib import contextmanager
from uuid import UUID

import pika
from fastapi.encoders import jsonable_encoder

COMPLETED = "task.completed"
HISTORY_READY = "task.history.ready"
log = logging.getLogger("tracker.mq")
logging.getLogger("pika").setLevel(logging.CRITICAL + 1)


@contextmanager
def channel(role, confirmed=False):
    hosts = os.getenv("MQ_HOSTS", "rabbit").split(",")
    credentials = pika.PlainCredentials(f"tracker_{role}", os.environ[f"MQ_{role.upper()}_PASSWORD"])
    for host in hosts:
        endpoint = pika.ConnectionParameters(
            host=host,
            virtual_host="tracker",
            credentials=credentials,
            heartbeat=6,
            socket_timeout=1.5,
            stack_timeout=3,
            blocked_connection_timeout=4,
        )
        try:
            connection = pika.BlockingConnection(endpoint)
        except (OSError, pika.exceptions.AMQPError) as exc:
            log.warning("amqp_connect_failed role=%s node=%s reason=%s", role, host, type(exc).__name__)
        else:
            log.info("amqp_connected role=%s node=%s", role, host)
            break
    else:
        raise ConnectionError("No AMQP node available")
    try:
        ch = connection.channel()
        ch.basic_qos(prefetch_count=1)
        if confirmed:
            ch.confirm_delivery()
        yield ch
    finally:
        if connection.is_open:
            try:
                connection.close()
            except pika.exceptions.AMQPError:
                pass


def publish(ch, event_type, payload):
    ch.basic_publish(
        exchange=event_type,
        routing_key=event_type,
        body=json.dumps(jsonable_encoder(payload)).encode(),
        properties=pika.BasicProperties(
            message_id=str(payload["event_id"]), type=event_type, delivery_mode=2,
            content_type="application/json",
        ),
        mandatory=True,
    )


def deliveries(ch, queue, stop):
    for method, properties, body in ch.consume(queue, inactivity_timeout=1):
        if stop.is_set():
            return
        if method is None:
            continue
        try:
            event = json.loads(body)
            event_id = UUID(event["event_id"])
            if properties.message_id != str(event_id) or properties.type != queue:
                raise ValueError("wrong envelope")
        except (ValueError, TypeError, KeyError):
            log.error("message_rejected queue=%s reason=invalid_envelope", queue)
            ch.basic_reject(method.delivery_tag, requeue=False)
            continue
        yield method.delivery_tag, event_id, event


def run_loop(name, work, stop=None):
    stop = stop or threading.Event()
    while not stop.is_set():
        try:
            work(stop)
        except Exception as exc:
            # Connection exceptions may include connection parameters. Log the class only.
            log.warning("retry operation=%s reason=%s", name, type(exc).__name__)
            stop.wait(1)


def initialize():
    queue_size = int(os.getenv("MQ_QUORUM_SIZE", "1"))
    queue_args = {"x-queue-type": "classic"}
    if queue_size > 1:
        queue_args = {
            "x-queue-type": "quorum",
            "x-quorum-initial-group-size": queue_size,
            "x-delivery-limit": -1,
        }
    with channel("setup") as ch:
        for name in (COMPLETED, HISTORY_READY):
            ch.exchange_declare(exchange=name, exchange_type="direct", durable=True)
            ch.queue_declare(queue=name, durable=True, arguments=queue_args)
            ch.queue_bind(queue=name, exchange=name, routing_key=name)
    log.info("topology_ready replicas=%s", queue_size)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    initialize()
