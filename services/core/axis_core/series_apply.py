"""Persist series revisions and apply occurrence dates. No broker calls here."""

import uuid
from datetime import date, datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from axis_core import db
from axis_core.projects import fail, record
from axis_core.series_rules import (
    chunk_range,
    coverage_end,
    emits_section,
    expand_dates,
    first_date,
    job_payload,
    local_today,
    materialized_until,
    pristine_instance,
    revision_for,
    same_content,
    split_windows,
    validate_result,
    window_version,
)
from axis_core.tasks import (
    PRIORITY_NAME,
    bump_task,
    current_links,
    load_task,
    next_order,
    replace_links,
    require_live,
    require_project_open,
    require_section,
    task_dto,
    write_history,
)

CONSUMER = "core-series"
MAX_WINDOWS = 24
HORIZON_BATCH = 20
MAX_RESULT_RECOVERIES = 3
RESULT_GRACE_SECONDS = 60
FINAL_INBOX = frozenset({"applied", "obsolete"})
ACTIVE_ATTEMPTS = (
    "assigned",
    "accepted",
    "working",
    "waiting",
    "paused",
    "review",
    "rework",
)


def inbox_complete(outcome):
    """Applied and obsolete jobs stay closed. A rejected delivery may be retried."""
    return outcome in FINAL_INBOX


def next_recovery(last_error):
    """Count another republish of a queued window. Exhausted after MAX_RESULT_RECOVERIES."""
    count = 0
    if isinstance(last_error, str) and last_error.startswith("LOST:"):
        try:
            count = int(last_error[5:])
        except ValueError:
            count = 0
    count += 1
    return count, count > MAX_RESULT_RECOVERIES


def _rule_from_row(row):
    return {
        "frequency": row["frequency"],
        "weekdays": list(row["weekdays"]) if row["weekdays"] else None,
        "month_day": row["month_day"],
        "start_date": row["start_date"],
        "end_date": row["end_date"],
        "timezone": row["timezone"],
        "skip_dates": list(row["skip_dates"] or []),
        "effective_from": row["effective_from_date"],
        "version": row["version"],
        "template": row["task_template"] if isinstance(row["task_template"], dict) else {},
    }


def load_revisions(conn, series_id):
    rows = conn.execute(
        """SELECT * FROM series_revision WHERE series_id=%s ORDER BY version""",
        (series_id,),
    ).fetchall()
    return [_rule_from_row(row) for row in rows]


def load_series(conn, workspace_id, series_id, lock=False):
    row = conn.execute(
        "SELECT * FROM series WHERE workspace_id=%s AND id=%s" + (" FOR UPDATE" if lock else ""),
        (workspace_id, series_id),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def _template_dto(template):
    priority = template.get("priority", 3)
    links = []
    for item in template.get("links") or []:
        link = {"url": item["url"]}
        if item.get("label"):
            link["label"] = item["label"]
        links.append(link)
    project_id = template.get("project_id")
    section_id = template.get("section_id")
    return {
        "title": template["title"],
        "description_md": template.get("description_md"),
        "project_id": str(project_id) if project_id else None,
        "section_id": str(section_id) if section_id else None,
        "priority": PRIORITY_NAME.get(priority, priority),
        "links": links,
    }


def series_dto(conn, row):
    revisions = load_revisions(conn, row["id"])
    current = next(item for item in revisions if item["version"] == row["version"])
    applied = conn.execute(
        """SELECT from_date, until_date FROM series_window
           WHERE series_id=%s AND state='applied'""",
        (row["id"],),
    ).fetchall()
    until = materialized_until(
        current["start_date"],
        current["end_date"],
        [(item["from_date"], item["until_date"]) for item in applied],
    )
    return {
        "id": str(row["id"]),
        "version": row["version"],
        "template": _template_dto(current["template"]),
        "rule": {
            "frequency": current["frequency"],
            "weekdays": current["weekdays"],
            "month_day": current["month_day"],
            "start_date": current["start_date"].isoformat(),
            "end_date": current["end_date"].isoformat() if current["end_date"] else None,
            "timezone": current["timezone"],
        },
        "skip_dates": [day.isoformat() for day in sorted(current["skip_dates"])],
        "materialized_until": until.isoformat(),
        "state": row["state"],
    }


def snapshot_template(conn, task):
    links = []
    for item in current_links(conn, task["id"]):
        link = {"url": item["url"]}
        if item.get("label"):
            link["label"] = item["label"]
        links.append(link)
    return {
        "title": task["title"],
        "description_md": task["description_md"],
        "project_id": str(task["project_id"]) if task["project_id"] else None,
        "section_id": str(task["section_id"]) if task["section_id"] else None,
        "priority": task["priority"],
        "links": links,
    }


def active_plan(conn, workspace_id, task_id):
    # calendar_interval is created by revision 005: one active task_plan per task.
    return conn.execute(
        """SELECT 1 FROM calendar_interval
           WHERE workspace_id=%s AND task_id=%s AND kind='task_plan' AND state='active'
           LIMIT 1""",
        (workspace_id, task_id),
    ).fetchone()


def active_attempt(conn, task_id):
    present = conn.execute("SELECT to_regclass('public.attempt') AS rel").fetchone()
    if not present or not present["rel"]:
        return False
    return conn.execute(
        """SELECT 1 FROM attempt a
           JOIN assignment g ON g.id=a.assignment_id
           WHERE g.task_id=%s AND a.state = ANY(%s)
           LIMIT 1""",
        (task_id, list(ACTIVE_ATTEMPTS)),
    ).fetchone()


def _system_history(conn, task, action, data):
    conn.execute(
        """INSERT INTO history_event(workspace_id,entity_kind,entity_id,action,actor_type,
           task_id,task_version,operation_id,data)
           VALUES(%s,'task',%s,%s,'system',%s,%s,%s,%s)""",
        (
            task["workspace_id"],
            task["id"],
            action,
            task["id"],
            task["version"],
            db.operation_id.get(),
            Jsonb(data),
        ),
    )
    db.record_change(conn, "task", task["id"], task["version"])


def _insert_revision(conn, series, actor_id, version, rule, template, skips, effective_from):
    conn.execute(
        """INSERT INTO series_revision(workspace_id,series_id,version,frequency,weekdays,month_day,
           start_date,end_date,timezone,skip_dates,effective_from_date,task_template,created_by)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            series["workspace_id"],
            series["id"],
            version,
            rule["frequency"],
            rule["weekdays"],
            rule["month_day"],
            rule["start_date"],
            rule["end_date"],
            rule["timezone"],
            skips,
            effective_from,
            Jsonb(template),
            actor_id,
        ),
    )


def _obsolete_from(conn, series_id, day):
    """Drop queued and applied windows that cross the new revision boundary."""
    rows = conn.execute(
        """SELECT id FROM series_window
           WHERE series_id=%s AND state IN ('queued','applied') AND until_date>%s
           FOR UPDATE""",
        (series_id, day),
    ).fetchall()
    if not rows:
        return
    ids = [row["id"] for row in rows]
    conn.execute("UPDATE series_window SET state='obsolete' WHERE id = ANY(%s)", (ids,))
    conn.execute(
        """UPDATE outbox_event SET status='failed', last_error_code='OBSOLETE', lease_id=NULL
           WHERE window_id = ANY(%s) AND status IN ('pending','leased')""",
        (ids,),
    )


def _enqueue_window(conn, series, revision, frm, until, causation_id):
    # Initial expansion can split a window between local dates and the worker.
    # Neither covered dates nor already queued jobs should consume the next batch.
    covered = conn.execute(
        """SELECT range_agg(daterange(from_date, until_date)) @> daterange(%s,%s) AS full
           FROM series_window WHERE series_id=%s AND series_version=%s
             AND state <> 'obsolete' AND from_date < %s AND until_date > %s""",
        (frm, until, series["id"], revision["version"], until, frm),
    ).fetchone()
    if covered["full"]:
        return None
    window_id = uuid.uuid4()
    inserted = conn.execute(
        """INSERT INTO series_window(id,workspace_id,series_id,series_version,from_date,until_date,state)
           VALUES(%s,%s,%s,%s,%s,%s,'queued') ON CONFLICT DO NOTHING RETURNING id""",
        (
            window_id,
            series["workspace_id"],
            series["id"],
            revision["version"],
            frm,
            until,
        ),
    ).fetchone()
    if not inserted:
        return None
    skips = [day for day in revision["skip_dates"] if frm <= day < until]
    payload = job_payload(series["id"], revision["version"], revision, frm, until, skips)
    conn.execute(
        """INSERT INTO outbox_event(id,workspace_id,window_id,routing_key,schema_version,payload,
           correlation_id,causation_id,status)
           VALUES(%s,%s,%s,'series.expand',1,%s,%s,%s,'pending')""",
        (
            uuid.uuid4(),
            series["workspace_id"],
            window_id,
            Jsonb(payload),
            uuid.uuid4(),
            causation_id,
        ),
    )
    return window_id


def _mark_applied_window(conn, series, revision, frm, until):
    existing = conn.execute(
        """SELECT id, state FROM series_window
           WHERE series_id=%s AND series_version=%s AND from_date=%s AND until_date=%s""",
        (series["id"], revision["version"], frm, until),
    ).fetchone()
    if existing:
        if existing["state"] != "applied":
            conn.execute(
                """UPDATE series_window SET state='applied', applied_at=now(), last_error=NULL
                   WHERE id=%s""",
                (existing["id"],),
            )
        return existing["id"]
    window_id = uuid.uuid4()
    conn.execute(
        """INSERT INTO series_window(id,workspace_id,series_id,series_version,from_date,until_date,
           state,applied_at) VALUES(%s,%s,%s,%s,%s,%s,'applied',now())""",
        (
            window_id,
            series["workspace_id"],
            series["id"],
            revision["version"],
            frm,
            until,
        ),
    )
    return window_id


def _dates_for(revision, frm, until):
    return expand_dates(
        revision["frequency"],
        revision["start_date"],
        revision["end_date"],
        frm,
        until,
        revision.get("weekdays"),
        revision.get("month_day"),
        [day for day in revision["skip_dates"] if frm <= day < until],
    )


def schedule_series(conn, series, causation_id, today, local_until=None):
    """Queue uncovered windows. Dates before `local_until` are calculated in this transaction."""
    revisions = load_revisions(conn, series["id"])
    current = next(item for item in revisions if item["version"] == series["version"])
    first = first_date(current)
    horizon = coverage_end(current, today, first)
    queued = 0
    for version, frm, until in split_windows(
        revisions, series["stopped_from_date"], current["start_date"], horizon
    ):
        revision = next(item for item in revisions if item["version"] == version)
        cursor = frm
        if local_until is not None and frm < local_until:
            cursor = min(until, local_until)
            for piece_from, piece_until in chunk_range(frm, cursor):
                apply_dates(
                    conn,
                    series,
                    revision,
                    piece_from,
                    piece_until,
                    _dates_for(revision, piece_from, piece_until),
                )
                _mark_applied_window(conn, series, revision, piece_from, piece_until)
        if cursor < until and queued < MAX_WINDOWS:
            if _enqueue_window(conn, series, revision, cursor, until, causation_id):
                queued += 1
    return queued


def _live_section(conn, workspace_id, project_id, section_id):
    if not section_id or not project_id:
        return None
    row = conn.execute(
        """SELECT id FROM project_section
           WHERE workspace_id=%s AND project_id=%s AND id=%s AND archived_at IS NULL""",
        (workspace_id, project_id, section_id),
    ).fetchone()
    return row["id"] if row else None


def _link_rows(template):
    rows = []
    for item in template.get("links") or []:
        link = {"url": item["url"], "source_kind": "external_link"}
        if item.get("label"):
            link["label"] = item["label"]
        rows.append(link)
    return rows


def _effective_template(conn, workspace_id, template):
    project_id = template.get("project_id")
    section_id = template.get("section_id")
    project = uuid.UUID(str(project_id)) if project_id else None
    section = _live_section(
        conn, workspace_id, project, uuid.UUID(str(section_id)) if section_id else None
    )
    return {
        "title": template["title"],
        "description_md": template.get("description_md"),
        "project_id": project,
        "section_id": section,
        "priority": template["priority"],
        "links": template.get("links") or [],
    }


def _generated_template(conn, series_id, version):
    row = conn.execute(
        """SELECT task_template FROM series_revision
           WHERE series_id=%s AND version=%s""",
        (series_id, version),
    ).fetchone()
    template = row["task_template"] if row else {}
    if not isinstance(template, dict):
        return {}
    project_id = template.get("project_id")
    section_id = template.get("section_id")
    return {
        "title": template.get("title"),
        "description_md": template.get("description_md"),
        "project_id": project_id,
        "section_id": section_id,
        "priority": template.get("priority"),
        "links": template.get("links") or [],
    }


def _write_task_fields(conn, task_id, template, plan_date):
    conn.execute(
        """UPDATE task SET title=%s, description_md=%s, priority=%s, project_id=%s, section_id=%s,
           plan_date=%s, version=version+1, updated_at=now() WHERE id=%s""",
        (
            template["title"],
            template["description_md"],
            template["priority"],
            template["project_id"],
            template["section_id"],
            plan_date,
            task_id,
        ),
    )


def _insert_task(conn, series, template, day):
    task_id = uuid.uuid4()
    conn.execute(
        """INSERT INTO task(id,workspace_id,title,description_md,status,priority,project_id,
           section_id,assignee_id,sort_order,plan_date,series_id,series_local_date,created_by)
           VALUES(%s,%s,%s,%s,'planned',%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            task_id,
            series["workspace_id"],
            template["title"],
            template["description_md"],
            template["priority"],
            template["project_id"],
            template["section_id"],
            series["created_by"],
            next_order(conn, series["workspace_id"], None),
            day,
            series["id"],
            day,
            series["created_by"],
        ),
    )
    replace_links(conn, series["workspace_id"], task_id, series["created_by"], _link_rows(template))
    created = conn.execute("SELECT * FROM task WHERE id=%s", (task_id,)).fetchone()
    _system_history(
        conn,
        created,
        "series.generate",
        {"series_id": str(series["id"]), "date": day.isoformat()},
    )
    return created


def _load_occurrence(conn, series_id, day, lock=False):
    return conn.execute(
        """SELECT * FROM series_occurrence WHERE series_id=%s AND occurrence_date=%s"""
        + (" FOR UPDATE" if lock else ""),
        (series_id, day),
    ).fetchone()


def _task_row(conn, task_id):
    if task_id is None:
        return None
    return conn.execute(
        """SELECT t.*,
      EXISTS(SELECT 1 FROM checklist_item WHERE task_id=t.id) OR
      EXISTS(SELECT 1 FROM task_comment WHERE task_id=t.id) AS has_notes
      FROM task t WHERE t.id=%s""",
        (task_id,),
    ).fetchone()


def _remember_override(conn, occurrence):
    if occurrence and not occurrence["override"] and occurrence["state"] == "generated":
        conn.execute(
            """UPDATE series_occurrence SET override=true, updated_at=now()
               WHERE series_id=%s AND occurrence_date=%s""",
            (occurrence["series_id"], occurrence["occurrence_date"]),
        )


def apply_dates(conn, series, revision, frm, until, dates):
    """Create, refresh, restore or retire occurrences. Individually edited rows stay."""
    wanted = set(dates)
    day = frm
    while day < until:
        occurrence = _load_occurrence(conn, series["id"], day, True)
        if day in wanted:
            _ensure_day(conn, series, revision, day, occurrence)
        else:
            _retire_day(conn, series, day, occurrence)
        day += timedelta(days=1)


def _ensure_day(conn, series, revision, day, occurrence):
    if occurrence and occurrence["state"] == "skipped":
        return
    template = _effective_template(conn, series["workspace_id"], revision["template"])
    if occurrence is None:
        created = _insert_task(conn, series, template, day)
        conn.execute(
            """INSERT INTO series_occurrence(workspace_id,series_id,occurrence_date,generated_version,
               task_id,state) VALUES(%s,%s,%s,%s,%s,'generated')""",
            (series["workspace_id"], series["id"], day, revision["version"], created["id"]),
        )
        return
    task = _task_row(conn, occurrence["task_id"])
    links = current_links(conn, task["id"]) if task else []
    if (
        task
        and occurrence["state"] == "generated"
        and occurrence["generated_version"] == revision["version"]
        and task["plan_date"] == day
        and task["archived_at"] is None
        and task["deleted_at"] is None
        and same_content(task, template, links)
    ):
        return
    previous = _generated_template(conn, series["id"], occurrence["generated_version"])
    attempt = active_attempt(conn, task["id"]) if task else False
    if not pristine_instance(task, occurrence, previous, links, bool(attempt)):
        _remember_override(conn, occurrence)
        return
    if task is None:
        created = _insert_task(conn, series, template, day)
        conn.execute(
            """UPDATE series_occurrence SET task_id=%s, state='generated', generated_version=%s,
               updated_at=now() WHERE series_id=%s AND occurrence_date=%s""",
            (created["id"], revision["version"], series["id"], day),
        )
        return
    _write_task_fields(conn, task["id"], template, day)
    replace_links(
        conn, series["workspace_id"], task["id"], series["created_by"], _link_rows(template)
    )
    if task["archived_at"] is not None and occurrence["state"] == "superseded":
        conn.execute(
            "UPDATE task SET archived_at=NULL, updated_at=now() WHERE id=%s",
            (task["id"],),
        )
    updated = conn.execute("SELECT * FROM task WHERE id=%s", (task["id"],)).fetchone()
    conn.execute(
        """UPDATE series_occurrence SET state='generated', generated_version=%s, updated_at=now()
           WHERE series_id=%s AND occurrence_date=%s""",
        (revision["version"], series["id"], day),
    )
    _system_history(
        conn,
        updated,
        "series.refresh",
        {"series_id": str(series["id"]), "date": day.isoformat()},
    )


def _retire_from(conn, series, day):
    """Retire generated instances on or after the stop boundary. Manual edits stay."""
    rows = conn.execute(
        """SELECT occurrence_date FROM series_occurrence
           WHERE series_id=%s AND occurrence_date>=%s
           ORDER BY occurrence_date
           FOR UPDATE""",
        (series["id"], day),
    ).fetchall()
    for row in rows:
        occurrence = _load_occurrence(conn, series["id"], row["occurrence_date"], True)
        _retire_day(conn, series, row["occurrence_date"], occurrence)


def _retire_day(conn, series, day, occurrence):
    if occurrence is None or occurrence["state"] == "skipped":
        return
    task = _task_row(conn, occurrence["task_id"])
    previous = _generated_template(conn, series["id"], occurrence["generated_version"])
    links = current_links(conn, task["id"]) if task else []
    attempt = active_attempt(conn, task["id"]) if task else False
    if (
        not pristine_instance(task, occurrence, previous, links, bool(attempt))
        or (task and active_plan(conn, series["workspace_id"], task["id"]))
        or (
            task
            and conn.execute(
                "SELECT 1 FROM task WHERE parent_id=%s LIMIT 1", (task["id"],)
            ).fetchone()
        )
    ):
        _remember_override(conn, occurrence)
        return
    conn.execute(
        """UPDATE series_occurrence SET state='superseded', updated_at=now()
           WHERE series_id=%s AND occurrence_date=%s""",
        (series["id"], day),
    )
    if task and task["status"] == "planned" and task["deleted_at"] is None:
        conn.execute(
            """UPDATE task SET archived_at=coalesce(archived_at, now()), version=version+1,
               updated_at=now() WHERE id=%s""",
            (task["id"],),
        )
        updated = conn.execute("SELECT * FROM task WHERE id=%s", (task["id"],)).fetchone()
        _system_history(
            conn,
            updated,
            "series.supersede",
            {"series_id": str(series["id"]), "date": day.isoformat()},
        )


def _seed_first(conn, actor_id, task, series_id, day, version):
    conn.execute(
        """INSERT INTO series_occurrence(workspace_id,series_id,occurrence_date,generated_version,
           task_id,state) VALUES(%s,%s,%s,%s,%s,'generated')""",
        (task["workspace_id"], series_id, day, version, task["id"]),
    )
    updated = bump_task(
        conn,
        task["id"],
        plan_date=day,
        series_id=series_id,
        series_local_date=day,
    )
    write_history(
        conn,
        actor_id,
        updated,
        "series.bind",
        {"series_id": str(series_id), "date": day.isoformat()},
    )
    return updated


def create_series(conn, actor, task, rule):
    require_live(task)
    if task["status"] != "planned" or task["series_id"] is not None:
        fail(409, "INVALID_TRANSITION")
    if active_plan(conn, actor["workspace_id"], task["id"]) or active_attempt(conn, task["id"]):
        fail(409, "INVALID_TRANSITION")
    if task["project_id"] is not None:
        require_project_open(conn, actor, task["project_id"], True)
        require_section(conn, actor["workspace_id"], task["project_id"], task["section_id"])
    opening = first_date({**rule, "skip_dates": []})
    if opening is None:
        fail(422, "VALIDATION_ERROR")
    if task["plan_date"] is not None and task["plan_date"] != opening:
        fail(409, "INVALID_TRANSITION")
    template = snapshot_template(conn, task)
    series_id = uuid.uuid4()
    conn.execute(
        """INSERT INTO series(id,workspace_id,version,state,created_by)
           VALUES(%s,%s,1,'active',%s)""",
        (series_id, actor["workspace_id"], actor["id"]),
    )
    series = {
        "id": series_id,
        "workspace_id": actor["workspace_id"],
        "version": 1,
        "state": "active",
        "stopped_from_date": None,
        "created_by": actor["id"],
    }
    _insert_revision(conn, series, actor["id"], 1, rule, template, [], rule["start_date"])
    seeded = _seed_first(conn, actor["id"], task, series_id, opening, 1)
    stored = load_series(conn, actor["workspace_id"], series_id, True)
    today = local_today(rule["timezone"])
    schedule_series(
        conn, stored, db.operation_id.get() or series_id, today, opening + timedelta(days=1)
    )
    record(conn, actor["id"], "series.create", series_id, "series", 1)
    fresh = load_series(conn, actor["workspace_id"], series_id)
    data = {"series": series_dto(conn, fresh), "task": task_dto(conn, seeded)}
    data["_versions"] = [
        {"resource_type": "series", "id": str(series_id), "version": 1},
        {"resource_type": "task", "id": str(seeded["id"]), "version": seeded["version"]},
    ]
    return data


def _replace_revision(conn, actor_id, series, rule, template, skips, effective_from):
    version = series["version"] + 1
    _insert_revision(conn, series, actor_id, version, rule, template, skips, effective_from)
    conn.execute(
        "UPDATE series SET version=%s, updated_at=now() WHERE id=%s",
        (version, series["id"]),
    )
    _obsolete_from(conn, series["id"], effective_from)
    updated = load_series(conn, series["workspace_id"], series["id"], True)
    today = local_today(rule["timezone"])
    schedule_series(conn, updated, db.operation_id.get() or series["id"], today, effective_from)
    record(conn, actor_id, "series.update", series["id"], "series", version)
    return load_series(conn, series["workspace_id"], series["id"])


def patch_series(conn, actor_id, series, rule, template, effective_from):
    if effective_from < rule["start_date"]:
        fail(422, "VALIDATION_ERROR")
    if rule["end_date"] is not None and effective_from > rule["end_date"]:
        fail(422, "VALIDATION_ERROR")
    current = next(
        item for item in load_revisions(conn, series["id"]) if item["version"] == series["version"]
    )
    updated = _replace_revision(
        conn,
        actor_id,
        series,
        rule,
        template,
        list(current["skip_dates"]),
        effective_from,
    )
    data = series_dto(conn, updated)
    data["_versions"] = [
        {"resource_type": "series", "id": str(series["id"]), "version": updated["version"]}
    ]
    return data


def skip_date(conn, actor_id, series, day, expected_task_version):
    revisions = load_revisions(conn, series["id"])
    current = next(item for item in revisions if item["version"] == series["version"])
    if series["state"] != "active":
        fail(409, "INVALID_TRANSITION")
    if day < current["start_date"] or (
        current["end_date"] is not None and day > current["end_date"]
    ):
        fail(422, "VALIDATION_ERROR")
    if revision_for(revisions, day, series["stopped_from_date"]) is None:
        fail(409, "INVALID_TRANSITION")
    occurrence = _load_occurrence(conn, series["id"], day, True)
    task_version = None
    task_id = None
    if occurrence and occurrence["task_id"]:
        if expected_task_version is None:
            fail(422, "VALIDATION_ERROR")
        task = conn.execute(
            "SELECT * FROM task WHERE id=%s FOR UPDATE",
            (occurrence["task_id"],),
        ).fetchone()
        if task["version"] != expected_task_version:
            fail(409, "VERSION_CONFLICT")
        if task["status"] == "planned" and not active_attempt(conn, task["id"]):
            task = bump_task(
                conn, task["id"], archived_at=task["archived_at"] or datetime.now(timezone.utc)
            )
            write_history(
                conn,
                actor_id,
                task,
                "series.skip",
                {"series_id": str(series["id"]), "date": day.isoformat()},
            )
        task_version = task["version"]
        task_id = task["id"]
        conn.execute(
            """UPDATE series_occurrence SET state='skipped', updated_at=now()
               WHERE series_id=%s AND occurrence_date=%s""",
            (series["id"], day),
        )
    elif occurrence:
        conn.execute(
            """UPDATE series_occurrence SET state='skipped', updated_at=now()
               WHERE series_id=%s AND occurrence_date=%s""",
            (series["id"], day),
        )
    else:
        if expected_task_version is not None:
            fail(422, "VALIDATION_ERROR")
    skips = sorted(set(current["skip_dates"]) | {day})
    updated = _replace_revision(
        conn,
        actor_id,
        series,
        current,
        current["template"],
        skips,
        day,
    )
    # The revision copy includes the skip. Keep the skipped occurrence from being regenerated.
    conn.execute(
        """INSERT INTO series_occurrence(workspace_id,series_id,occurrence_date,generated_version,
           task_id,state)
           VALUES(%s,%s,%s,%s,%s,'skipped')
           ON CONFLICT (workspace_id, series_id, occurrence_date)
           DO UPDATE SET state='skipped', generated_version=EXCLUDED.generated_version, updated_at=now()""",
        (series["workspace_id"], series["id"], day, updated["version"], task_id),
    )
    data = series_dto(conn, updated)
    if task_version is not None:
        data["task_id"] = str(task_id)
        data["task_version"] = task_version
    versions = [{"resource_type": "series", "id": str(series["id"]), "version": updated["version"]}]
    if task_version is not None:
        versions.append({"resource_type": "task", "id": str(task_id), "version": task_version})
    data["_versions"] = versions
    return data


def stop_series(conn, actor_id, series, effective_from):
    revisions = load_revisions(conn, series["id"])
    current = next(item for item in revisions if item["version"] == series["version"])
    if series["state"] != "active":
        fail(409, "INVALID_TRANSITION")
    if effective_from < current["start_date"]:
        fail(422, "VALIDATION_ERROR")
    version = series["version"] + 1
    _insert_revision(
        conn,
        series,
        actor_id,
        version,
        current,
        current["template"],
        list(current["skip_dates"]),
        effective_from,
    )
    conn.execute(
        """UPDATE series SET version=%s, state='stopped', stopped_from_date=%s, updated_at=now()
           WHERE id=%s""",
        (version, effective_from, series["id"]),
    )
    _obsolete_from(conn, series["id"], effective_from)
    updated = load_series(conn, series["workspace_id"], series["id"], True)
    _retire_from(conn, updated, effective_from)
    today = local_today(current["timezone"])
    schedule_series(conn, updated, db.operation_id.get() or series["id"], today, None)
    record(conn, actor_id, "series.stop", series["id"], "series", version)
    fresh = load_series(conn, series["workspace_id"], series["id"])
    data = series_dto(conn, fresh)
    data["_versions"] = [
        {"resource_type": "series", "id": str(series["id"]), "version": fresh["version"]}
    ]
    return data


def section_in_use(conn, section_id):
    """Series ids that can still create a task in this section. Empty when the section is free."""
    try:
        section_id = uuid.UUID(str(section_id))
    except (ValueError, TypeError, AttributeError):
        return []
    rows = conn.execute(
        """SELECT DISTINCT s.id
           FROM series s
           JOIN series_revision r ON r.series_id=s.id
           WHERE r.task_template->>'section_id'=%s
           ORDER BY s.id""",
        (str(section_id),),
    ).fetchall()
    found = []
    for row in rows:
        series = conn.execute("SELECT * FROM series WHERE id=%s", (row["id"],)).fetchone()
        revisions = load_revisions(conn, series["id"])
        if not revisions:
            continue
        current = max(revisions, key=lambda item: item["version"])
        today = local_today(current["timezone"])
        if emits_section(revisions, series["stopped_from_date"], section_id, today):
            found.append(str(series["id"]))
    return found


def note_plan_override(conn, task):
    """Keep series_local_date when one instance is moved. Call after the task update."""
    if not task or not task.get("series_id") or not task.get("series_local_date"):
        return
    if task["plan_date"] == task["series_local_date"]:
        return
    conn.execute(
        """UPDATE series_occurrence SET override=true, updated_at=now()
           WHERE series_id=%s AND occurrence_date=%s AND task_id=%s""",
        (task["series_id"], task["series_local_date"], task["id"]),
    )


def materialize_visible(conn, workspace_id, from_date, until_date):
    """Fill gaps inside a visible half-open range. Caller may already hold the workspace lock."""
    if from_date is None or until_date is None or until_date <= from_date:
        return
    conn.execute("SELECT id FROM workspace WHERE id=%s FOR UPDATE", (workspace_id,))
    rows = conn.execute(
        """SELECT id FROM series WHERE workspace_id=%s
           AND (state='active' OR stopped_from_date>%s)""",
        (workspace_id, from_date),
    ).fetchall()
    for row in rows:
        series = load_series(conn, workspace_id, row["id"], True)
        revisions = load_revisions(conn, series["id"])
        # Select the revision for each date before applying its rule bounds.
        for version, frm, until in split_windows(
            revisions, series["stopped_from_date"], from_date, until_date
        ):
            for piece_from, piece_until in chunk_range(frm, until):
                if (
                    window_version(revisions, series["stopped_from_date"], piece_from, piece_until)
                    != version
                ):
                    continue
                revision = next(item for item in revisions if item["version"] == version)
                dates = expand_dates(
                    revision["frequency"],
                    revision["start_date"],
                    revision["end_date"],
                    piece_from,
                    piece_until,
                    revision.get("weekdays"),
                    revision.get("month_day"),
                    [day for day in revision["skip_dates"] if piece_from <= day < piece_until],
                )
                apply_dates(conn, series, revision, piece_from, piece_until, dates)
                _mark_applied_window(conn, series, revision, piece_from, piece_until)


def accept_result(conn, message):
    """Apply one Worker result. Duplicate and stale deliveries do not create a second task."""
    validate_result(message)
    payload = message["payload"]
    series_id = uuid.UUID(payload["series_id"])
    located = conn.execute(
        "SELECT workspace_id FROM series WHERE id=%s",
        (series_id,),
    ).fetchone()
    if not located:
        _inbox(conn, None, message, None, "rejected", "UNKNOWN_SERIES")
        return "rejected"
    workspace_id = located["workspace_id"]
    conn.execute("SELECT id FROM workspace WHERE id=%s FOR UPDATE", (workspace_id,))
    existing = conn.execute(
        """SELECT outcome FROM inbox_event
           WHERE workspace_id=%s AND consumer=%s AND event_id=%s""",
        (workspace_id, CONSUMER, uuid.UUID(message["causation_id"])),
    ).fetchone()
    if existing and inbox_complete(existing["outcome"]):
        return "duplicate"
    job = conn.execute(
        "SELECT * FROM outbox_event WHERE id=%s FOR UPDATE",
        (uuid.UUID(message["causation_id"]),),
    ).fetchone()
    if not job or job["routing_key"] != "series.expand":
        _inbox(conn, workspace_id, message, None, "rejected", "UNKNOWN_JOB")
        return "rejected"
    if str(job["correlation_id"]) != message["correlation_id"]:
        raise ValueError("correlation_id")
    job_payload = job["payload"] if isinstance(job["payload"], dict) else {}
    if any(
        job_payload.get(key) != payload.get(key)
        for key in ("series_id", "series_version", "from_date", "until_date")
    ):
        _inbox(conn, workspace_id, message, job["window_id"], "rejected", "WINDOW_MISMATCH")
        return "rejected"
    series = load_series(conn, workspace_id, series_id, True)
    revisions = load_revisions(conn, series_id)
    frm = date.fromisoformat(payload["from_date"])
    until = date.fromisoformat(payload["until_date"])
    version = window_version(revisions, series["stopped_from_date"], frm, until)
    if version != payload["series_version"]:
        conn.execute(
            "UPDATE series_window SET state='obsolete' WHERE id=%s AND state='queued'",
            (job["window_id"],),
        )
        _inbox(conn, workspace_id, message, job["window_id"], "obsolete", "STALE_REVISION")
        return "obsolete"
    revision = next(item for item in revisions if item["version"] == version)
    try:
        expected = expand_dates(
            job_payload["frequency"],
            job_payload["start_date"],
            job_payload["end_date"],
            job_payload["from_date"],
            job_payload["until_date"],
            job_payload.get("weekdays"),
            job_payload.get("month_day"),
            job_payload.get("skip_dates") or (),
        )
    except ValueError:
        _inbox(conn, workspace_id, message, job["window_id"], "rejected", "BAD_JOB")
        return "rejected"
    got = [date.fromisoformat(item) for item in payload["dates"]]
    if got != expected:
        _inbox(conn, workspace_id, message, job["window_id"], "rejected", "DATE_MISMATCH")
        return "rejected"
    apply_dates(conn, series, revision, frm, until, expected)
    conn.execute(
        """UPDATE series_window SET state='applied', applied_at=now(), last_error=NULL
           WHERE id=%s""",
        (job["window_id"],),
    )
    _inbox(conn, workspace_id, message, job["window_id"], "applied", None)
    return "applied"


def _inbox(conn, workspace_id, message, window_id, outcome, reason):
    if workspace_id is None:
        return
    conn.execute(
        """INSERT INTO inbox_event(workspace_id,consumer,event_id,response_event_id,window_id,outcome,reason_code)
           VALUES(%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (workspace_id, consumer, event_id) DO UPDATE SET
             response_event_id=EXCLUDED.response_event_id,
             window_id=EXCLUDED.window_id,
             outcome=EXCLUDED.outcome,
             reason_code=EXCLUDED.reason_code,
             processed_at=now()
           WHERE inbox_event.outcome='rejected'""",
        (
            workspace_id,
            CONSUMER,
            uuid.UUID(message["causation_id"]),
            uuid.UUID(message["event_id"]),
            window_id,
            outcome,
            reason,
        ),
    )


def recover_unfinished(conn):
    """Republish queued windows whose result never applied. Retries stay bounded."""
    rows = conn.execute(
        """SELECT w.id AS window_id, w.last_error, o.id AS outbox_id, i.outcome
           FROM series_window w
           JOIN outbox_event o ON o.window_id=w.id AND o.routing_key='series.expand'
           LEFT JOIN inbox_event i
             ON i.workspace_id=w.workspace_id AND i.consumer=%s AND i.event_id=o.id
           WHERE w.state='queued' AND o.status='sent' AND (
             i.outcome='rejected' OR (
               i.event_id IS NULL AND o.sent_at<=now() - (%s * interval '1 second')
             )
           )""",
        (CONSUMER, RESULT_GRACE_SECONDS),
    ).fetchall()
    recovered = 0
    for row in rows:
        if inbox_complete(row["outcome"]):
            continue
        count, exhausted = next_recovery(row["last_error"])
        if exhausted:
            conn.execute(
                "UPDATE series_window SET state='failed', last_error='LOST' WHERE id=%s",
                (row["window_id"],),
            )
            conn.execute(
                """UPDATE outbox_event SET status='failed', last_error_code='LOST',
                          lease_id=NULL, lease_until=NULL WHERE id=%s""",
                (row["outbox_id"],),
            )
            continue
        conn.execute(
            """UPDATE outbox_event SET status='pending', next_attempt_at=now(),
                      lease_id=NULL, lease_until=NULL, last_error_code='LOST'
               WHERE id=%s AND status='sent'""",
            (row["outbox_id"],),
        )
        conn.execute(
            "UPDATE series_window SET last_error=%s WHERE id=%s",
            ("LOST:" + str(count), row["window_id"]),
        )
        recovered += 1
    return recovered


def enqueue_horizon(conn):
    """Plan the next local month for active series. Already covered windows are left as they are."""
    workspace = conn.execute("SELECT id FROM workspace FOR UPDATE").fetchone()
    if not workspace:
        return 0
    recover_unfinished(conn)
    rows = conn.execute(
        """SELECT s.id, r.timezone
           FROM series s
           JOIN series_revision r ON r.series_id=s.id AND r.version=s.version
           WHERE s.workspace_id=%s AND s.state='active'
           ORDER BY s.updated_at, s.id""",
        (workspace["id"],),
    ).fetchall()
    total = 0
    worked = 0
    for item in rows:
        if worked >= HORIZON_BATCH:
            break
        series = load_series(conn, workspace["id"], item["id"], True)
        queued = schedule_series(conn, series, uuid.uuid4(), local_today(item["timezone"]), None)
        if queued:
            worked += 1
            total += queued
    return total


def read_series_for_actor(conn, actor, series_id):
    row = load_series(conn, actor["workspace_id"], series_id)
    if actor["role"] != "owner":
        fail(404, "NOT_FOUND")
    return series_dto(conn, row)


def prepare_task(conn, actor, task_id):
    return load_task(conn, actor, task_id, True)
