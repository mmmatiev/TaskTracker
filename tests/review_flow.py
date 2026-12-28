"""M5 integration checks. Only called on the disposable rehearsal deployment."""

import uuid
from urllib.parse import quote

from agent_flow import agent, grant, tool
from smoke import require


class Work:
    def __init__(self, send, owner_id, extra=(), reservation=None):
        self.send = send
        self.owner = owner_id
        self.tid = send("POST", "/tasks", {"title": "M5 " + str(uuid.uuid4())[:8]}, 201)["id"]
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
    require(
        w.resolve(one, "answer", 422, option_id=two["options"][0]["id"]) == "VALIDATION_ERROR",
        "wrong option",
    )
    require(
        w.resolve(one, "answer", text_md="primary")["attempt"]["state"] == "waiting", "first answer"
    )
    require(
        w.resolve(two, "answer", option_id=two["options"][0]["id"])["attempt"]["state"] == "paused",
        "last answer",
    )
    for step in (1, 2):
        tool(w.token, "submit_result", w.args(body_md="early"), "INVALID_TRANSITION")
        w.write("report_progress", action="resume")
        if step == 1:
            note = w.question("FYI", False)
        args = w.args(body_md="result " + str(step), links=[{"url": "https://example.org"}])
        receipt = tool(w.token, "submit_result", args)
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
            require(w.resolve(row, "accept")["task"]["status"] == "done", "accept")
    require(
        send("GET", "/decisions/" + note["id"])["status"] == "cancelled", "question not cancelled"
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
