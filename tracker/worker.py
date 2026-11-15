"""Calculate deadline outcomes and relay them with the same event ID."""

import logging
import signal
import threading
from datetime import datetime

from tracker import mq

log = logging.getLogger("tracker.worker")


def outcome_at(completed, deadline):
    if deadline is None:
        return "no_deadline"
    return "on_time" if completed <= deadline else "late"


def parse_timestamp(raw):
    timestamp = datetime.fromisoformat(raw)
    if timestamp.utcoffset() is None:
        raise ValueError("timezone required")
    return timestamp


def work(stop):
    with mq.channel("worker", confirmed=True) as ch:
        for tag, event_id, event in mq.deliveries(ch, mq.COMPLETED, stop):
            try:
                completed = parse_timestamp(event["completed_at"])
                raw_deadline = event["deadline"]
                deadline = None if raw_deadline is None else parse_timestamp(raw_deadline)
                outcome = outcome_at(completed, deadline)
            except (ValueError, TypeError, KeyError):
                log.error("completion_rejected event=%s reason=invalid_timestamp", event_id)
                ch.basic_reject(tag, requeue=False)
                continue
            try:
                mq.publish(ch, mq.HISTORY_READY, {"event_id": event_id, "outcome": outcome})
            except Exception:
                log.warning("result_retry event=%s", event_id)
                raise
            ch.basic_ack(tag)
            log.info("result_published event=%s outcome=%s", event_id, outcome)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    mq.run_loop("worker", work, stop)
