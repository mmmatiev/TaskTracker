"""PostgreSQL transactions and the Redis task-list cache."""

import json
import logging
import os

import psycopg
import redis
from fastapi.encoders import jsonable_encoder
from psycopg.rows import dict_row

log = logging.getLogger("tracker.storage")
TASK_FIELDS = "id, title, deadline, created_at, completed_at"
DATABASE_ERRORS = (psycopg.OperationalError, psycopg.errors.QueryCanceled)
cache = redis.Redis(
    host=os.getenv("REDIS_HOST", "redis"),
    username="tracker_cache",
    password=os.getenv("REDIS_PASSWORD"),
    socket_timeout=0.5,
    socket_connect_timeout=0.5,
    retry=redis.retry.Retry(redis.backoff.NoBackoff(), 0),
    decode_responses=True,
)


def connect():
    return psycopg.connect(
        host=os.getenv("DB_HOST", "db"),
        dbname="tracker",
        user="tracker_api",
        password=os.environ["DB_APP_PASSWORD"],
        connect_timeout=2,
        options="-c statement_timeout=2500 -c lock_timeout=2000 -c timezone=UTC",
        row_factory=dict_row,
    )


def tasks(operation_id):
    # Use one snapshot for the version and rows, even if a writer commits mid-request.
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        version = db.execute("SELECT generation, version FROM task_cache_version").fetchone()
        key = f"tasks:{version['generation']}:{version['version']}"
        try:
            cached = cache.get(key)
            if cached is not None:
                log.info("cache_hit operation=%s version=%s", operation_id, version["version"])
                return json.loads(cached)
        except (redis.RedisError, ValueError) as exc:
            log.warning("cache_fallback operation=%s reason=%s", operation_id, type(exc).__name__)
            return db.execute(f"SELECT {TASK_FIELDS} FROM tasks ORDER BY created_at DESC, id").fetchall()
        log.info("cache_miss operation=%s version=%s", operation_id, version["version"])
        rows = db.execute(f"SELECT {TASK_FIELDS} FROM tasks ORDER BY created_at DESC, id").fetchall()
    try:
        cache.set(key, json.dumps(jsonable_encoder(rows)), ex=60)
    except redis.RedisError as exc:
        log.warning("cache_fallback operation=%s reason=%s", operation_id, type(exc).__name__)
    return rows


def bump_version(db):
    db.execute("UPDATE task_cache_version SET version = version + 1")


def create_task(title, deadline):
    with connect() as db:
        task = db.execute(
            f"INSERT INTO tasks (title, deadline) VALUES (%s, %s) RETURNING {TASK_FIELDS}",
            (title, deadline),
        ).fetchone()
        bump_version(db)
        return task


def edit_task(task_id, fields):
    # Names come from this whitelist; all values are parameters.
    assignments = [f"{field} = %s" for field in ("title", "deadline") if field in fields]
    params = [fields[field] for field in ("title", "deadline") if field in fields]
    with connect() as db:
        task = db.execute(
            f"UPDATE tasks SET {', '.join(assignments)} WHERE id = %s RETURNING {TASK_FIELDS}",
            (*params, task_id),
        ).fetchone()
        if task is not None:
            bump_version(db)
        return task


def delete_task(task_id):
    with connect() as db:
        deleted = db.execute("DELETE FROM tasks WHERE id = %s RETURNING id", (task_id,)).fetchone()
        if deleted:
            bump_version(db)
        return deleted is not None


def complete_task(task_id):
    with connect() as db:
        task = db.execute(
            f"SELECT {TASK_FIELDS} FROM tasks WHERE id = %s FOR UPDATE", (task_id,)
        ).fetchone()
        if task is None or task["completed_at"] is not None:
            return task, None
        task = db.execute(
            f"UPDATE tasks SET completed_at = clock_timestamp() WHERE id = %s RETURNING {TASK_FIELDS}",
            (task_id,),
        ).fetchone()
        event = db.execute(
            """INSERT INTO outbox (task_id, title, deadline, completed_at)
               VALUES (%(id)s, %(title)s, %(deadline)s, %(completed_at)s) RETURNING id""",
            task,
        ).fetchone()
        bump_version(db)
        return task, event["id"]


def pending_events():
    with connect() as db:
        return db.execute(
            """SELECT id AS event_id, deadline, completed_at FROM outbox
               WHERE published_at IS NULL ORDER BY completed_at, id LIMIT 32"""
        ).fetchall()


def mark_published(event_id):
    with connect() as db:
        db.execute(
            "UPDATE outbox SET published_at = clock_timestamp() WHERE id = %s AND published_at IS NULL",
            (event_id,),
        )


def save_history(event_id, outcome):
    with connect() as db:
        saved = db.execute(
            """INSERT INTO task_history (event_id, task_id, title, deadline, completed_at, outcome)
               SELECT id, task_id, title, deadline, completed_at, %s FROM outbox WHERE id = %s
               ON CONFLICT (event_id) DO NOTHING RETURNING event_id""",
            (outcome, event_id),
        ).fetchone()
        if saved:
            return "history_saved"
        exists = db.execute("SELECT 1 FROM task_history WHERE event_id = %s", (event_id,)).fetchone()
        return "history_duplicate" if exists else "history_unknown_event"


def history():
    with connect() as db:
        return db.execute(
            """SELECT event_id, task_id, title, deadline, completed_at, outcome
               FROM task_history ORDER BY completed_at DESC, event_id DESC"""
        ).fetchall()
