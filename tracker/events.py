"""API background loops for the transactional outbox and history."""

import logging

from tracker import mq, storage

log = logging.getLogger("tracker.events")
OUTCOMES = {"on_time", "late", "no_deadline"}


def relay_outbox(stop):
    with mq.channel("api", confirmed=True) as ch:
        while not stop.is_set():
            for event in storage.pending_events():
                if stop.is_set():
                    return
                event_id = event["event_id"]
                try:
                    mq.publish(ch, mq.COMPLETED, event)
                    storage.mark_published(event_id)
                except Exception:
                    log.warning("outbox_retry event=%s", event_id)
                    raise
                log.info("outbox_published event=%s", event_id)
            ch.connection.process_data_events(time_limit=0.4)


def collect_history(stop):
    with mq.channel("api") as ch:
        for tag, event_id, event in mq.deliveries(ch, mq.HISTORY_READY, stop):
            outcome = event.get("outcome")
            if not isinstance(outcome, str) or outcome not in OUTCOMES:
                log.error("history_rejected event=%s reason=invalid_outcome", event_id)
                ch.basic_reject(tag, requeue=False)
                continue
            try:
                status = storage.save_history(event_id, outcome)
            except Exception:
                log.warning("history_retry event=%s", event_id)
                raise
            if status == "history_unknown_event":
                log.error("history_rejected event=%s reason=unknown_event", event_id)
                ch.basic_reject(tag, requeue=False)
                continue
            ch.basic_ack(tag)
            log.info("%s event=%s outcome=%s", status, event_id, outcome)
