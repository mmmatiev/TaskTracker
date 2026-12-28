"""M5 integration checks. Only called on the disposable rehearsal deployment."""

import uuid
from urllib.parse import quote

from agent_flow import agent, grant, rpc, tool
from smoke import require


class Work:
    def __init__(self, send, owner_id, extra=(), reservation=None, due=None):
        self.send = send
        self.owner = owner_id
        task = {"title": "M5 " + str(uuid.uuid4())[:8]}
        if due:
            task["due"] = due
        if extra:
            task["project_id"] = send("POST", "/projects", {"name": task["title"]}, 201)["id"]
        self.tid = send("POST", "/tasks", task, 201)["id"]
        self.path = "/tasks/" + self.tid
        grants = [grant(p, "task", self.tid) for p in ("read_terms", *extra)]
        self.uid, self.token = agent(send, "executor", grants)
        terms = dict(
            expected_result_md="report",
            acceptance_criteria=["complete"],
            restrictions_md="local",
            materials=[],
        )
        body = dict(expected_version=1, agent_id=self.uid, terms=terms)
        if reservation:
            body["review_reservation"] = reservation
        result = send("POST", self.path + "/assign", body, 201)
        self.slot = result.get("review_reservation")
        self.aid = result["attempt"]["id"]
        self.v = result["task"]["version"]
        self.write("accept_task", action="accept")
        self.write("report_progress", action="start")

    def args(self, **params):
        return dict(
            task_id=self.tid,
            attempt_id=self.aid,
            expected_version=self.v,
            idempotency_key=str(uuid.uuid4()),
            **params,
        )

    def write(self, name, **params):
        return self.advance(tool(self.token, name, self.args(**params))["data"])

    def advance(self, data):
        require(data["task"]["version"] == self.v + 1, "not one task bump")
        self.v += 1
        return data

    def question(self, text, blocking=True):
        return self.write(
            "request_input",
            kind="question",
            to_user_id=self.owner,
            text_md=text,
            blocking=blocking,
            options=[{"label": "Yes"}],
        )["decision"]

    def resolve(self, row, outcome, expected=200, **fields):
        body = dict(expected_version=self.v, attempt_id=self.aid, outcome=outcome, **fields)
        if row.get("result_version_id"):
            body["result_version_id"] = row["result_version_id"]
        data = self.send("POST", "/decisions/" + row["id"] + "/resolve", body, expected)
        return self.advance(data) if expected == 200 else data["error"]["code"]

    def results(self):
        return self.send("GET", self.path + "/attempts/" + self.aid + "/results")["items"]


def exercise(send, owner_id):
    w = Work(send, owner_id)
    one, two = w.question("Sources?"), w.question("Format?")
    snapshot = tool(w.token, "get_my_tasks", {})
    require(
        [d["id"] for d in snapshot["items"][0]["open_decisions"]] == [one["id"], two["id"]],
        "snapshot lost question",
    )
    require(
        w.resolve(one, "answer", 422, option_id=two["options"][0]["id"]) == "VALIDATION_ERROR",
        "wrong option",
    )
    require(
        w.resolve(one, "answer", text_md="primary")["attempt"]["state"] == "waiting", "first answer"
    )
    require(
        w.resolve(two, "answer", option_id=two["options"][0]["id"], text_md="Selected")["attempt"][
            "state"
        ]
        == "paused",
        "last answer",
    )
    delta = tool(w.token, "get_my_tasks", dict(mode="delta", cursor=snapshot["delta_cursor"]))
    answers = [i["decision"] for i in delta["items"] if i["kind"] == "decision"]
    require(
        len(answers) == 2
        and answers[0]["response"]["text_md"] == "primary"
        and answers[1]["response"]["text_md"] == "Selected"
        and answers[1]["response"]["option_id"] == two["options"][0]["id"],
        "lost delta answers",
    )
    for step in (1, 2):
        tool(w.token, "submit_result", w.args(body_md="early"), "INVALID_TRANSITION")
        w.write("report_progress", action="resume")
        if step == 1:
            note = w.question("FYI", False)
        args = w.args(body_md="result " + str(step), links=[{"url": "https://example.org"}])
        # I2: the transport delivered the headers, but the client lost the outcome.
        rpc(w.token, "tools/call", {"name": "submit_result", "arguments": args}, discard_body=True)
        committed = w.results()
        require(len(committed) == step, "submission not committed before retry")
        receipt = tool(w.token, "submit_result", args)
        require(receipt["data"]["result"]["id"] == committed[0]["id"], "retry changed result ID")
        require(receipt == tool(w.token, "submit_result", args), "submit replay")
        tool(w.token, "submit_result", dict(args, body_md="different"), "IDEMPOTENCY_MISMATCH")
        data = w.advance(receipt["data"])
        require(list(data["result"]) == ["id"], "result body leak")
        row = data["decision"]
        results = w.results()
        require(
            len(results) == step and results[0]["id"] == row["result_version_id"],
            "duplicate result",
        )
        reviews = send("GET", f"/decisions?task_id={w.tid}&kind=review&status=open")["items"]
        require(reviews == [row], "open review count")
        if step == 1:
            require(w.resolve(row, "rework", 422) == "VALIDATION_ERROR", "empty rework")
            w.resolve(row, "rework", text_md="fix")
        else:
            snapshot = tool(w.token, "get_my_tasks", {})
            require(w.resolve(row, "accept")["task"]["status"] == "done", "accept")
    require(
        send("GET", "/decisions/" + note["id"])["status"] == "cancelled", "question not cancelled"
    )
    delta = tool(w.token, "get_my_tasks", dict(mode="delta", cursor=snapshot["delta_cursor"]))
    require(
        delta["items"][-1]["kind"] == "remove"
        and any(i.get("decision", {}).get("status") == "accepted" for i in delta["items"][:-1]),
        "decision before remove",
    )
    context = dict(task_id=w.tid, attempt_id=w.aid, parts=["decisions"], limit=1)
    first = tool(w.token, "get_task_context", context)
    require("task" not in first and first["decisions"]["next_cursor"], "closed attempt data")
    second = tool(
        w.token,
        "get_task_context",
        dict(context, section="decisions", cursor=first["decisions"]["next_cursor"]),
    )
    require(second["decisions"]["items"][0]["id"] == two["id"], "cursor skipped answer")
    tool(
        w.token,
        "get_task",
        dict(task_id=w.tid, result_version_id=row["result_version_id"]),
        "NOT_FOUND",
    )
    events = []
    query = ""
    while True:
        page = send("GET", w.path + "/history?limit=3" + query)
        events.extend(page["items"])
        if not page["next_cursor"]:
            break
        query = "&cursor=" + quote(page["next_cursor"], safe="")
    for kind, uid in [
        ("question.open", w.uid),
        ("question.answer", owner_id),
        ("submit_result", w.uid),
        ("review.rework", owner_id),
        ("review.accept", owner_id),
    ]:
        matched = [e for e in events if e["kind"] == kind]
        require(
            matched
            and all(
                e["actor"]["id"] == uid
                and e["at"]
                and e["attempt_id"] == w.aid
                and e["decision_id"]
                for e in matched
            ),
            "history " + kind,
        )
    require(
        {e["result_version_id"] for e in events if e["kind"] == "submit_result"}
        == {r["id"] for r in results},
        "versions missing",
    )
    print("M5 questions, resume, replay, rework, acceptance and history OK")


def calendar_flow(send, owner_id):
    from datetime import date, timedelta
    from urllib.parse import urlencode

    settings = send("GET", "/settings")
    hours = [dict(weekday=n, start_local="09:00", end_local="18:00") for n in range(1, 8)]
    send(
        "PATCH",
        "/settings",
        dict(expected_version=settings["version"], patch=dict(timezone="UTC", work_hours=hours)),
    )
    day = (date.today() + timedelta(days=400 + uuid.uuid4().int % 5000)).isoformat()

    def span(start, end):
        return dict(
            start_at=day + "T" + start + ":00Z", end_at=day + "T" + end + ":00Z", timezone="UTC"
        )

    intervals = "/calendar/intervals"

    def event(start, end):
        return send(
            "POST",
            intervals,
            dict(kind="event", participant_id=owner_id, title="Meeting", **span(start, end)),
            201,
        )

    def windows():
        params = dict(
            participant_id=owner_id,
            from_at=day + "T09:00:00Z",
            until_at=day + "T18:00:00Z",
            timezone="UTC",
            duration_minutes=30,
        )
        return [
            (s["start_at"][11:16], s["end_at"][11:16])
            for s in send("GET", "/calendar/free?" + urlencode(params))["slots"]
        ]

    event("14:00", "15:00")
    w = Work(send, owner_id, ("propose_reschedule", "read_task"), span("12:30", "13:00"))
    slot = w.slot
    ctx = tool(w.token, "get_task_context", dict(task_id=w.tid, parts=["review_reservation"]))
    require(ctx["review_reservation"]["interval_id"] == slot["id"], "own reserve")
    path = intervals + "/" + slot["id"]
    require(
        windows() == [("09:00", "12:30"), ("13:00", "14:00"), ("15:00", "18:00")], "owner windows"
    )
    send(
        "POST",
        intervals,
        dict(
            kind="task_plan",
            participant_id=w.uid,
            task_id=w.tid,
            expected_version=w.v,
            **span("10:00", "12:00"),
        ),
        201,
    )
    w.v = send("GET", w.path)["version"]
    today = f"/today?date={day}&timezone=UTC"
    hidden = send("GET", today)
    visible = send("GET", today + "&agent_ids=" + w.uid)
    require(
        not hidden["agent_lanes"] and len(visible["agent_lanes"][0]["schedule"]["items"]) == 1,
        "agent lane visibility",
    )
    expected = [("09:00", "12:30"), ("13:00", "14:00"), ("15:00", "18:00")]
    for snapshot in (hidden, visible):
        actual = [
            (s["start_at"][11:16], s["end_at"][11:16]) for s in snapshot["free_slots"]["items"]
        ]
        require(actual == expected, "lane changed reserved owner windows")
    proposal = w.write(
        "request_input",
        kind="reschedule",
        interval_id=slot["id"],
        expected_interval_version=1,
        proposed=span("15:30", "16:00"),
        reason="later",
    )["decision"]
    busy = event("15:30", "16:00")
    require(
        w.resolve(proposal, "accept", 409, expected_interval_version=1) == "SCHEDULE_CONFLICT",
        "missed conflict",
    )
    require(
        send("GET", path) == slot
        and send("GET", "/decisions/" + proposal["id"])["status"] == "open",
        "conflict changed records",
    )
    send("POST", intervals + "/" + busy["id"] + "/release", dict(expected_version=busy["version"]))
    w.resolve(proposal, "accept", expected_interval_version=1)
    require(send("GET", path)["start_at"][11:16] == "15:30", "proposal move")
    old = w.write("submit_result", body_md="first")["decision"]
    require(send("GET", path)["result_version_id"] == old["result_version_id"], "first binding")
    new = w.write(
        "submit_result", body_md="second", replaces_result_version_id=old["result_version_id"]
    )["decision"]
    detail = tool(
        w.token, "get_task", dict(task_id=w.tid, result_version_id=old["result_version_id"])
    )
    require(detail["body_md"] == "first", "exact version")
    detail = tool(w.token, "get_task", dict(task_id=w.tid, include=["results", "decisions"]))
    require(
        len(detail["sections"]["results"]["items"]) == 2
        and len(detail["sections"]["decisions"]["items"]) == 3,
        "review sections",
    )
    require(w.resolve(old, "accept", 409) == "STALE_RESULT", "accepted old version")
    slot = send("GET", path)
    require(
        slot["review_binding_state"] == "needs_confirmation"
        and slot["result_version_id"] == old["result_version_id"]
        and slot["pending_result_version_id"] == new["result_version_id"],
        "silent rebind",
    )
    send(
        "POST",
        path + "/bind_review",
        dict(
            expected_version=w.v,
            expected_interval_version=slot["version"],
            attempt_id=w.aid,
            result_version_id=new["result_version_id"],
        ),
    )
    w.v += 1
    require(send("GET", path)["result_version_id"] == new["result_version_id"], "rebind")
    w.resolve(new, "accept")
    require(send("GET", path)["review_binding_state"] == "finished", "unfinished review")
    finished = send("GET", w.path + "/assignment")["review_reservations"]
    require(len(finished) == 1 and finished[0]["id"] == slot["id"], "lost finished reserve")
    send(
        "POST",
        path + "/release",
        dict(expected_version=w.v, expected_interval_version=finished[0]["version"]),
    )
    require(
        windows() == [("09:00", "14:00"), ("15:00", "18:00")],
        "finished release did not restore windows",
    )
    print("M5 calendar, reservation conflict, replacement and exact binding OK")


def handoff(send, owner_id):
    w = Work(send, owner_id)
    uid, token = agent(send, "executor", [grant("read_terms", "task", w.tid)])
    old = w.args(body_md="late")
    prev = w.token
    q = w.question("unanswered")
    data = w.advance(
        send(
            "POST",
            w.path + "/assign",
            dict(agent_id=uid, previous_attempt_id=w.aid, expected_version=w.v, reason="handoff"),
            201,
        )
    )
    w.aid = data["attempt"]["id"]
    w.token = token
    w.write("accept_task", action="accept")
    w.write("report_progress", action="start")
    row = w.write("submit_result", body_md="replacement")["decision"]
    tool(prev, "submit_result", old, "ATTEMPT_CLOSED")
    require(
        send("GET", "/decisions/" + q["id"])["status"] == "cancelled" and len(w.results()) == 1,
        "handoff",
    )
    w.resolve(row, "reject", reason="wrong")
    task = send("POST", w.path + "/lifecycle", dict(action="start", expected_version=w.v))
    require(task["status"] == "working" and task["assignee_id"] == owner_id, "owner continuation")
    print("M5 late submission rejected and owner resumed OK")


def today_flow(send, owner_id):
    from datetime import date, timedelta

    day = (date.today() + timedelta(days=400 + uuid.uuid4().int % 5000)).isoformat()
    for priority in ["P2", "P1", "P4"]:
        send("POST", "/tasks", dict(title="day", priority=priority, plan_date=day), 201)
    w = Work(send, owner_id)
    first, second = w.question("First"), w.question("Second")
    base = f"/today?date={day}&timezone=UTC&agent_ids={w.uid}&limit=1"
    snapshot = send("GET", base)
    require(
        snapshot["agent_lanes"][0]["agent_id"] == w.uid and snapshot["change_cursor"], "Today lane"
    )
    planned = snapshot["day_tasks"]
    require(planned["items"][0]["priority"] == "P1", "Today day tasks")
    nxt = "&cursor=" + quote(planned["next_cursor"], safe="")
    page = send("GET", base + "&section=day_tasks" + nxt)
    require(
        page["items"][0]["priority"] == "P2" and page["as_of"] == snapshot["as_of"],
        "Today continuation",
    )
    send("GET", base + "&section=attention" + nxt, None, 410)
    att = send("GET", "/attention?kind=question&limit=1")
    cursor = "/attention?kind=question&limit=1&cursor=" + quote(att["next_cursor"], safe="")
    send("GET", cursor)
    w.resolve(first, "answer", text_md="primary")
    require(
        send("GET", cursor, None, 410)["error"]["code"] == "RESET_REQUIRED", "outdated attention"
    )
    send("GET", base + "&section=day_tasks" + nxt, None, 410)
    w.resolve(second, "cancel", reason="cancel")
    w.write("report_progress", action="resume")
    r = w.write("submit_result", body_md="final")["decision"]

    def queue():
        return [
            i
            for i in send("GET", "/today?section=attention&limit=100")["items"]
            if i["task_id"] == w.tid
        ]

    require([i["kind"] for i in queue()] == ["result"], "result missing")
    w.resolve(r, "reject", reason="mistake")
    require([i["reason_code"] for i in queue()] == ["rejected"], "rejected task")
    print("M5 Today, lane, priority, cursor reset and attention OK")


def overdue_flow(send, owner_id):
    from datetime import date, timedelta

    day = (date.today() + timedelta(days=6000 + uuid.uuid4().int % 5000)).isoformat()
    span = dict(start_at=day + "T12:30:00Z", end_at=day + "T13:00:00Z", timezone="UTC")
    w = Work(send, owner_id, reservation=span, due=dict(kind="datetime", at="2020-01-01T10:00:00Z"))

    def mine():
        return [i for i in send("GET", "/attention?limit=100")["items"] if i["task_id"] == w.tid]

    require([i["reason_code"] for i in mine()] == ["overdue"], "overdue")
    path = "/calendar/intervals/" + w.slot["id"]
    send(
        "POST",
        path + "/release",
        dict(expected_version=w.v, expected_interval_version=w.slot["version"]),
    )
    w.v += 1
    w.write("submit_result", body_md="late")
    require([i["kind"] for i in mine()] == ["result"], "overdue survived submission")
    require(send("GET", path)["state"] == "released", "late automatic reservation")
    snapshot = send("GET", f"/today?date={day}&timezone=UTC")
    require(
        not snapshot["schedule"]["items"] and len(snapshot["free_slots"]["items"]) == 1,
        "slot still busy",
    )
    print("M5 overdue became one review and released time stayed free")
