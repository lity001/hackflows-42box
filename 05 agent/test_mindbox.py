import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import cabinet_bridge as bridge


class MindBoxHttpTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        original = bridge.DB_PATH
        self.addCleanup(setattr, bridge, "DB_PATH", original)
        bridge.DB_PATH = str(Path(tmp.name) / "inventory.db")
        bridge.connect_db().close()

        class Handler(bridge.Handler):
            def log_message(self, *args):
                pass

        server = bridge.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.addCleanup(worker.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def call(self, path, payload=None, status=200):
        data = None if payload is None else json.dumps(payload).encode()
        req = Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            response = urlopen(req, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            self.assertEqual(response.status, status)
            body = response.read()
            return json.loads(body) if body else None

    def inventory(self, name, box, status="in", **extra):
        return self.call("/inventory/update", {
            "name": name, "box": box, "status": status, "quantity": 1,
            "open_door": False, **extra,
        })

    def study(self, action, payload, status=200):
        return self.call(f"/mindbox/study/{action}", payload, status)

    def create(self):
        return self.study("create", {
            "title": "Demo", "item_name": "Phone", "duration_seconds": 60,
            "cards": [{"question": "Translate it", "answer": "correct answer|alternate"}],
            "pass_count": 1, "reward_box": 4,
        })["task"]["id"]

    def task(self, task_id):
        return self.study("list", {"task_id": task_id})["tasks"][0]

    def finish_timer(self, task_id):
        with closing(bridge.connect_db()) as conn, conn:
            conn.execute("UPDATE mindbox_tasks SET deadline_at = 0 WHERE id = ?", (task_id,))

    def test_memory_shared_stock_and_history_without_door_commands(self):
        for box in (1, 2):
            self.inventory("Sensor", box)
            self.call("/mindbox/memory/save", {
                "name": "Sensor", "box": box, "fields": {"project": "Smart car"},
            })
        self.assertEqual(set(self.call("/inventory")[0]), {"name", "box", "quantity", "time"})
        self.inventory("Sensor", 1, "out")
        results = self.call("/mindbox/memory/search", {"terms": ["smart car"], "mode": "maker"})
        self.assertEqual([(row["box"], row["quantity"]) for row in results["items"]], [(1, 0), (2, 1)])
        self.assertEqual(len(self.call("/mindbox/memory/search", {})["items"]), 1)
        events = self.call("/mindbox/memory/history", {"box": 1, "name": "Sensor"})["events"]
        self.assertEqual([(e["status"], e["remaining"]) for e in events], [("out", 0), ("in", 1)])
        self.call("/serial/next", status=204)

    def test_home_and_maker_tags_are_saved_and_searched_independently(self):
        self.inventory("Camera", 1)
        self.call("/mindbox/memory/save", {
            "name": "Camera", "box": 1,
            "fields": {
                "home_tags": "家庭 视频 记录",
                "maker_tags": "创客 树莓派 CSI 摄像头",
            },
        })

        home = self.call("/mindbox/memory/search", {
            "query": "视频", "mode": "home",
        })["items"]
        maker = self.call("/mindbox/memory/search", {
            "query": "CSI", "mode": "maker",
        })["items"]
        self.assertEqual([item["name"] for item in home], ["Camera"])
        self.assertEqual(home[0]["home_tags"], "家庭 视频 记录")
        self.assertEqual([item["name"] for item in maker], ["Camera"])
        self.assertEqual(maker[0]["maker_tags"], "创客 树莓派 CSI 摄像头")
        self.assertEqual(home[0]["tags"], home[0]["home_tags"])

        self.assertEqual(
            self.call("/mindbox/memory/search", {
                "query": "CSI", "mode": "home",
            })["items"],
            [],
        )
        self.call("/mindbox/memory/save", {
            "name": "Camera", "box": 1,
            "fields": {"tags": "legacy household keywords"},
        })
        updated = self.call("/mindbox/memory/search", {
            "query": "legacy", "mode": "home",
        })["items"]
        self.assertEqual(updated[0]["home_tags"], "legacy household keywords")
        self.assertEqual(updated[0]["maker_tags"], "创客 树莓派 CSI 摄像头")

    def test_legacy_tags_migrate_once_without_resurrecting_cleared_tags(self):
        connection = sqlite3.connect(":memory:")
        self.addCleanup(connection.close)
        connection.execute(
            "CREATE TABLE mindbox_archive (box INTEGER NOT NULL, name TEXT NOT NULL, "
            "quantity INTEGER NOT NULL DEFAULT 0, time TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '', "
            "PRIMARY KEY (box, name))"
        )
        connection.execute(
            "INSERT INTO mindbox_archive (box, name, quantity, time, tags) "
            "VALUES (1, 'Old item', 1, '2026-12-19 00:00:00', 'legacy tags')"
        )
        bridge.mindbox.ensure_schema(connection)
        self.assertEqual(
            connection.execute(
                "SELECT home_tags FROM mindbox_archive WHERE name = 'Old item'"
            ).fetchone()[0],
            "legacy tags",
        )
        connection.execute(
            "UPDATE mindbox_archive SET home_tags = '' WHERE name = 'Old item'"
        )
        bridge.mindbox.ensure_schema(connection)
        self.assertEqual(
            connection.execute(
                "SELECT home_tags FROM mindbox_archive WHERE name = 'Old item'"
            ).fetchone()[0],
            "",
        )

    def test_only_visual_store_starts_and_early_matching_removal_interrupts(self):
        task_id = self.create()
        self.inventory("Phone", 1)
        self.inventory("Other", 2, observed=True)
        self.assertEqual(self.task(task_id)["status"], "waiting")
        self.inventory("Phone", 2, observed=True, time="2000-01-01 00:00:00")
        self.assertEqual(self.task(task_id)["status"], "running")
        self.inventory("Phone", 1, "out")
        self.assertEqual(self.task(task_id)["status"], "running")
        self.inventory("Phone", 2, "out", time="2099-01-01 00:00:00")
        self.assertEqual(self.task(task_id)["status"], "interrupted")
        self.study("reward", {"task_id": task_id}, status=409)
        self.call("/serial/next", status=204)

    def test_failed_quiz_cannot_release_reward(self):
        task_id = self.create()
        self.inventory("Phone", 2, observed=True)
        answers = {"task_id": task_id, "answers": ["wrong"]}
        self.study("submit", answers, status=409)
        self.finish_timer(task_id)
        view = self.task(task_id)
        self.assertEqual(view["questions"], ["Translate it"])
        self.assertNotIn("correct answer", json.dumps(view))
        self.assertEqual(self.study("submit", answers)["task"]["status"], "failed")
        self.study("reward", {"task_id": task_id}, status=409)
        self.call("/serial/next", status=204)

    def test_concurrent_reward_is_queued_once_and_requires_reply(self):
        task_id = self.create()
        self.inventory("Phone", 2, observed=True)
        self.finish_timer(task_id)
        self.assertEqual(self.study("submit", {
            "task_id": task_id, "answers": ["correct  ANSWER"],
        })["task"]["status"], "passed")
        with ThreadPoolExecutor(max_workers=6) as pool:
            ids = list(pool.map(lambda _: self.study("reward", {"task_id": task_id})["serial_event_ids"][0], range(6)))
        self.assertEqual(len(set(ids)), 1)
        event = self.call("/serial/next")
        self.assertEqual(event["id"], ids[0])
        self.assertEqual(json.loads(event["payload"]), {"action": "open_door", "box": 4})
        self.call("/serial/ack", {"id": event["id"]})
        self.assertEqual(self.task(task_id)["reward_status"], "sent")
        self.assertEqual(self.study("reward", {"task_id": task_id})["serial_event_ids"], [event["id"]])
        self.call("/serial/next", status=204)


if __name__ == "__main__":
    unittest.main()
