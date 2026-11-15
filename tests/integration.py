"""Run against the usual Compose stand. The broker-outage test stops rabbit."""

import json
import unittest
from uuid import uuid4

from scripts.lab import compose, completed_history, expect, wait_for


class TrackerTests(unittest.TestCase):
    def create(self, title=None, deadline=None):
        task = expect(201, "/tasks", "POST", {"title": title or f"Тест {uuid4().hex}", "deadline": deadline})
        self.addCleanup(self.delete_if_present, task["id"])
        return task

    def delete_if_present(self, task_id):
        if any(task["id"] == task_id for task in expect(200, "/tasks")):
            expect(204, f"/tasks/{task_id}", "DELETE")

    def test_hello_and_validation(self):
        self.assertEqual(expect(200, "/hello"), {"message": "hello-world"})
        for body in [
            {"title": "   "}, {"title": "x" * 201}, {"title": "x\x00"},
            {"title": "Часовой пояс", "deadline": "2026-11-15T12:00"},
            {"title": "Часовой пояс", "deadline": 10000},
        ]:
            with self.subTest(body=body):
                expect(422, "/tasks", "POST", body)
        expect(404, f"/tasks/{uuid4()}", "DELETE")

    def test_crud_cache_invalidation(self):
        expect(200, "/tasks")
        task = self.create("   Контроль CRUD   ", "2099-11-15T15:00:00+03:00")
        self.assertEqual(task["title"], "Контроль CRUD")
        self.assertIn(task, expect(200, "/tasks"))
        self.assertIn(task, expect(200, "/tasks"))
        path = "/tasks/" + task["id"]
        new = expect(200, path, "PATCH", {"title": "Обновлено", "deadline": None})
        self.assertIn(new, expect(200, "/tasks"))
        self.assertNotIn(task, expect(200, "/tasks"))
        expect(422, path, "PATCH", {})
        expect(422, path, "PATCH", {"title": None})
        expect(204, path, "DELETE")
        self.assertNotIn(new, expect(200, "/tasks"))

    def test_completion_is_idempotent_and_history_keeps_snapshot(self):
        task = self.create("Снимок при завершении", "2000-01-01T03:00:00+03:00")
        path = "/tasks/" + task["id"]
        completed = expect(200, path + "/complete", "POST")
        self.assertEqual(expect(200, path + "/complete", "POST"), completed)
        self.assertIn(completed, expect(200, "/tasks"))
        expect(200, path, "PATCH", {"title": "Новое название", "deadline": None})
        expect(204, path, "DELETE")
        entry = wait_for(lambda: completed_history(task["id"]), 18, "история после удаления")
        self.assertEqual(entry["title"], task["title"])
        self.assertEqual(entry["deadline"], task["deadline"])
        self.assertEqual(entry["completed_at"], completed["completed_at"])
        self.assertEqual(entry["outcome"], "late")

    def test_duplicate_delivery(self):
        task = self.create(deadline="2099-01-01T03:00:00+03:00")
        saved = expect(200, f"/tasks/{task['id']}/complete", "POST")
        entry = wait_for(lambda: completed_history(task["id"]), 18, "первая доставка")
        self.assertEqual(entry["outcome"], "on_time")
        payload = {
            "event_id": entry["event_id"], "completed_at": saved["completed_at"],
            "deadline": saved["deadline"],
        }
        code = (
            "import json, sys; from tracker import mq\n"
            "with mq.channel('api', confirmed=True) as ch:\n"
            "    mq.publish(ch, mq.COMPLETED, json.loads(sys.argv[1]))"
        )
        compose("exec", "-T", "api", "python", "-c", code, json.dumps(payload))
        wait_for(
            lambda: f"history_duplicate event={entry['event_id']}" in compose("logs", "--no-color", "api"),
            18, "подтверждена повторная доставка",
        )
        rows = [row for row in expect(200, "/history") if row["event_id"] == entry["event_id"]]
        self.assertEqual(rows, [entry])

    def test_outbox_recovery_after_broker_restart(self):
        task = self.create()
        compose("stop", "-t", "2", "rabbit")
        try:
            expect(200, f"/tasks/{task['id']}/complete", "POST")
            self.assertIsNone(completed_history(task["id"]))
            code = (
                "import sys; "
                "from tracker.storage import connect; "
                "db=connect(); "
                "print(db.execute('SELECT count(*) AS n FROM outbox WHERE task_id=%s AND published_at IS NULL', "
                "(sys.argv[1],)).fetchone()['n'])"
            )
            self.assertEqual(compose("exec", "-T", "api", "python", "-c", code, task["id"]), "1")
        finally:
            compose("start", "rabbit")
        entry = wait_for(lambda: completed_history(task["id"]), 35, "обработка outbox после запуска брокера")
        self.assertEqual(entry["outcome"], "no_deadline")

    def test_redis_fallback(self):
        task = self.create()
        compose("stop", "-t", "2", "redis")
        try:
            self.assertIn(task, expect(200, "/tasks"))
        finally:
            compose("start", "redis")


if __name__ == "__main__":
    unittest.main(verbosity=2)
