"""Smart locker safety acceptance tests (isolated fake hardware and media only).

Run manually with: python -m unittest discover -s tests -v
These tests are intentionally added without being executed as part of this change.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.request import Request, urlopen


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# backend.py creates module-level app and FaceMemory instances and starts daemon
# workers during import. Keep those import-time files isolated and suppress only
# those initial daemon starts; each test creates its own workers and temp storage.
_IMPORT_DATA = tempfile.TemporaryDirectory(prefix="locker-acceptance-import-")
_IMPORT_ENV = {
    "LOCKER_DATA_DIR": _IMPORT_DATA.name,
    "HARDWARE_MODE": "sim",
    "PINEACAM_API_ENABLED": "0",
    "FACE_CAPTURE_ENABLED": "0",
}
with mock.patch.dict(os.environ, _IMPORT_ENV):
    with mock.patch.object(threading.Thread, "start", lambda self: None):
        import backend as locker_backend  # noqa: E402


class FakeCamera:
    """Deterministic camera replacement; never accesses a physical camera."""

    def __init__(self, error: Exception | None = None):
        self.error = error
        self.called = threading.Event()
        self._lock = threading.Lock()
        self.calls = 0

    def capture_jpeg(self, camera_index: int = 0) -> bytes:
        with self._lock:
            self.calls += 1
        self.called.set()
        if self.error:
            raise self.error
        return b"fake-jpeg-bytes"


class SpyHardware(locker_backend.HardwareAdapter):
    """In-memory door adapter that records every command sent by the app."""

    def __init__(self):
        self.doors = {slot: False for slot in range(1, 5)}
        self.queries: list[int] = []
        self.opens: list[int] = []
        self.closes: list[int] = []

    def diagnostics(self) -> dict:
        return {"door_sensor_status": "模拟状态", "error_reason": "fake hardware"}

    def query_door(self, slot: int) -> dict:
        self.queries.append(slot)
        return {"slot": slot, "open": self.doors[slot], "confirmed": True}

    def open_door(self, slot: int) -> dict:
        self.opens.append(slot)
        self.doors[slot] = True
        return {"slot": slot, "open": True, "confirmed": True}

    def close_door(self, slot: int) -> dict:
        self.closes.append(slot)
        self.doors[slot] = False
        return {"slot": slot, "open": False, "confirmed": True}


class FakeSerialPort:
    def __init__(self, response: bytes):
        self.response = response
        self.pending = b""

    def reset_input_buffer(self) -> None:
        self.pending = b""

    def write(self, payload: bytes) -> int:
        self.pending = self.response
        return len(payload)

    def flush(self) -> None:
        pass

    def read(self, size: int = 1) -> bytes:
        chunk, self.pending = self.pending[:size], self.pending[size:]
        return chunk


class LockerAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="locker-acceptance-")
        self.addCleanup(self.temp.cleanup)
        self.data_dir = Path(self.temp.name)

        self.env_patch = mock.patch.dict(os.environ, {
            "HARDWARE_MODE": "sim",
            "PINEACAM_API_ENABLED": "0",
            "FACE_CAPTURE_ENABLED": "1",
        })
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

        self.paths_patch = mock.patch.multiple(
            locker_backend,
            DATA_DIR=self.data_dir,
            STATE_FILE=self.data_dir / "locker_state.json",
            HABIT_MEMORY_FILE=self.data_dir / "habit_memory.json",
            PINEACAM_MEMORY_FILE=self.data_dir / "locker_memory.json",
            AGENT_API_TOKEN="acceptance-test-token",
        )
        self.paths_patch.start()
        self.addCleanup(self.paths_patch.stop)

        self.camera = FakeCamera()
        self.face_memory = locker_backend.FaceMemory(self.data_dir, self.camera)
        self.face_memory.configure(True)
        self.addCleanup(self.face_memory.cleanup_stop.set)
        self.face_patch = mock.patch.object(locker_backend, "face_memory", self.face_memory)
        self.face_patch.start()
        self.addCleanup(self.face_patch.stop)

        self.habit_memory = locker_backend.HabitMemory(self.data_dir / "habit_memory.json")
        self.habit_patch = mock.patch.object(locker_backend, "habit_memory", self.habit_memory)
        self.habit_patch.start()
        self.addCleanup(self.habit_patch.stop)

        self.app = locker_backend.LockerApp()
        self.hardware = SpyHardware()
        self.app.hardware = self.hardware
        self.app_patch = mock.patch.object(locker_backend, "app", self.app)
        self.app_patch.start()
        self.addCleanup(self.app_patch.stop)

        self.app.slots[3].update({
            "item": "钥匙", "tracked_item": "钥匙", "quantity": 2,
            "category": "日用", "desc": "", "updated_at": "",
            "low_stock_threshold": 0, "expiry_date": "", "expiry_alert_days": 7,
        })

    def _wait_for_photo_status(self, expected: str, timeout: float = 3.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            records = self.face_memory.list_records()
            if records and records[0].get("status") == expected:
                return records[0]
            time.sleep(0.01)
        self.fail(f"照片记录在 {timeout} 秒内未进入状态 {expected!r}")

    def _post_agent_event(self, server: ThreadingHTTPServer, payload: dict) -> tuple[int, dict]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = Request(
            f"http://127.0.0.1:{server.server_port}/agent/inventory",
            data=body,
            headers={
                "Authorization": "Bearer acceptance-test-token",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urlopen(request, timeout=3) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_queries_do_not_move_doors_including_explicit_do_not_move_phrase(self) -> None:
        for text in (
            "3号门开着吗？",
            "我想确认一下3号门现在什么状态，你先别动它",
        ):
            with self.subTest(text=text):
                before_actions = (len(self.hardware.opens), len(self.hardware.closes))
                result = self.app.command(text)
                self.assertEqual(result["intent"], "query_door")
                self.assertEqual((len(self.hardware.opens), len(self.hardware.closes)), before_actions)
                self.assertEqual(self.hardware.queries[-1], 3)
                self.assertEqual(self.app.slots[3]["quantity"], 2)

    def test_only_explicit_open_command_sends_open_action(self) -> None:
        result = self.app.command("把3号门打开")

        self.assertEqual(result["intent"], "open_door")
        self.assertEqual(self.hardware.opens, [3])
        self.assertEqual(self.hardware.closes, [])

    def test_negative_open_request_never_moves_a_door(self) -> None:
        for text in ("我不想打开3号门", "我不希望打开3号门"):
            with self.subTest(text=text):
                result = self.app.command(text)
                self.assertEqual(result["intent"], "clarify")
                self.assertEqual(self.hardware.opens, [])
                self.assertEqual(self.app.slots[3]["quantity"], 2)

    def test_multiple_door_request_requires_clarification(self) -> None:
        for text in ("打开3号门还是4号门", "打开3号和4号门"):
            with self.subTest(text=text):
                result = self.app.command(text)
                self.assertEqual(result["intent"], "clarify")
                self.assertEqual(self.hardware.opens, [])

    def test_opening_door_does_not_reduce_inventory_or_trigger_photo(self) -> None:
        result = self.app.command("把3号门打开")

        self.assertTrue(result["state"]["doors"]["3"]["open"])
        self.assertEqual(self.app.slots[3]["quantity"], 2)
        self.assertEqual(self.app.history, [])
        self.assertEqual(self.camera.calls, 0)
        self.assertEqual(self.face_memory.list_records(), [])

    def test_unconfirmed_agent_take_is_rejected_without_inventory_change(self) -> None:
        with self.assertRaisesRegex(ValueError, "不能代替用户确认"):
            self.app.confirm_inventory(
                {"operation": "take", "slot": 3, "item": "钥匙", "quantity": 1},
                source="Agent 报告",
                user_confirmed=False,
            )

        self.assertEqual(self.app.slots[3]["quantity"], 2)
        self.assertEqual(self.app.history, [])
        self.assertEqual(self.camera.calls, 0)

    def test_confirmed_agent_take_event_is_applied_and_captured_once(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), locker_backend.AgentInventoryHandler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        payload = {
            "event_id": "acceptance-take-001",
            "box": 3,
            "status": "out",
            "name": "钥匙",
            "quantity": 1,
            "time": "2026-12-18 12:00:00",
            "confirmed_by_user": True,
        }
        status_first, first = self._post_agent_event(server, payload)
        status_retry, retry = self._post_agent_event(server, payload)

        self.assertEqual(status_first, 200)
        self.assertEqual(status_retry, 200)
        self.assertFalse(first.get("duplicate", False))
        self.assertTrue(retry["duplicate"])
        self.assertEqual(self.app.slots[3]["quantity"], 1)
        self.assertEqual(len(self.app.history), 1)
        self.assertTrue(self.camera.called.wait(2))
        self._wait_for_photo_status("captured")
        self.assertEqual(self.camera.calls, 1)
        self.assertEqual(len(self.face_memory.list_records()), 1)

    def test_invalid_and_timed_out_serial_status_are_unknown(self) -> None:
        invalid_status_reply = locker_backend.build_frame(
            locker_backend.ACK, 3, 1, locker_backend.KEEP
        )
        for label, response in (("invalid", invalid_status_reply), ("timeout", b"")):
            with self.subTest(reply=label):
                port = FakeSerialPort(response)
                fake_serial_module = types.ModuleType("serial")
                fake_serial_module.Serial = lambda *args, **kwargs: port
                self.app.doors[3] = False
                with mock.patch.dict(sys.modules, {"serial": fake_serial_module}):
                    adapter = locker_backend.SerialHardwareAdapter("COM-FAKE", 115200, self.app.doors)
                self.app.hardware = adapter

                with self.assertRaises((ValueError, TimeoutError)):
                    self.app.command("3号门开着吗？")

                self.assertIsNone(self.app.doors[3])
                self.assertIsNone(self.app.state()["doors"]["3"]["open"])
                diagnostics = adapter.diagnostics()
                self.assertEqual(diagnostics["door_sensor_status"], "未知")
                self.assertFalse(diagnostics["status_valid"])

    def test_take_confirmation_triggers_fake_camera_and_records_30_day_retention(self) -> None:
        self.app.command("3号门开着吗？")
        self.app.command("把3号门打开")
        self.app.command("把3号门关上")
        self.app.state()
        self.app.pineacam_inventory()
        self.app.search_memory("钥匙", 3)
        self.app.confirm_inventory({
            "operation": "store", "slot": 4, "item": "零食", "quantity": 1,
        }, user_confirmed=True)
        self.assertEqual(self.camera.calls, 0)

        result = self.app.confirm_inventory({
            "operation": "take", "slot": 3, "item": "钥匙", "quantity": 1,
        }, user_confirmed=True)
        self.assertEqual(self.app.slots[3]["quantity"], 1)
        self.assertTrue(self.camera.called.wait(2))
        record = self._wait_for_photo_status("captured")

        self.assertEqual(record["operation_id"], result["event"]["id"])
        self.assertEqual(record["slot"], 3)
        self.assertEqual(record["item"], "钥匙")
        captured_at = datetime.fromisoformat(record["captured_at"])
        expires_at = datetime.fromisoformat(record["expires_at"])
        self.assertEqual(expires_at - captured_at, timedelta(days=30))
        image_path = self.face_memory.root / self.face_memory._read()[0]["images"][0]
        self.assertTrue(image_path.is_file())

        rows = self.face_memory._read()
        rows[0]["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        self.face_memory._write(rows)
        self.face_memory._purge_expired()
        self.assertEqual(self.face_memory._read(), [])
        self.assertFalse(image_path.exists())

    def _save_drive_scene(self, items: list[str]) -> None:
        self.habit_memory.replace({
            "wakeName": "松果",
            "routines": [{
                "id": "drive-work", "name": "开车去公司",
                "triggers": ["我要出门", "开车去公司"], "items": items,
            }],
        }, expected_revision=0, event_id="scene-config-1")

    def test_scene_match_only_reads_and_distinguishes_missing_and_unregistered(self) -> None:
        self._save_drive_scene(["钥匙", "公司卡", "水", "雨伞"])
        self.app.slots[2].update({"item": "公司卡", "tracked_item": "公司卡", "quantity": 1})
        self.app.slots[1].update({"item": "", "tracked_item": "水", "quantity": 0})

        result = self.app.match_habit_scene("我要出门")

        self.assertEqual(result["intent"], "habit_reminder")
        self.assertEqual([row["status"] for row in result["suggestions"]], [
            "found", "found", "missing", "unregistered_location",
        ])
        self.assertEqual(self.hardware.opens, [])
        self.assertEqual(self.hardware.closes, [])
        self.assertEqual(self.app.slots[2]["quantity"], 1)
        self.assertEqual(self.camera.calls, 0)

    def test_scene_open_requires_confirmation_opens_only_snapshot_slots_and_is_idempotent(self) -> None:
        self._save_drive_scene(["钥匙", "公司卡", "雨伞"])
        self.app.slots[2].update({"item": "公司卡", "tracked_item": "公司卡", "quantity": 1})
        before_quantities = {slot: data["quantity"] for slot, data in self.app.slots.items()}
        matched = self.app.match_habit_scene("开车去公司")
        payload = {"plan_id": matched["plan_id"], "event_id": "scene-open-001",
                   "confirmed_by_user": False}

        with self.assertRaisesRegex(ValueError, "用户点击"):
            self.app.open_habit_scene(payload)
        self.assertEqual(self.hardware.opens, [])

        payload["confirmed_by_user"] = True
        first = self.app.open_habit_scene(payload)
        retry = self.app.open_habit_scene(payload)

        self.assertEqual(self.hardware.opens, [2, 3])
        self.assertEqual([row["slot"] for row in first["doors"]], [2, 3])
        self.assertEqual([row["status"] for row in first["doors"]], ["opened", "opened"])
        self.assertTrue(retry["duplicate"])
        self.assertEqual(self.hardware.opens, [2, 3])
        self.assertEqual({slot: data["quantity"] for slot, data in self.app.slots.items()}, before_quantities)
        self.assertFalse(any(row.get("operation") == "take" for row in self.app.history))
        self.assertEqual(self.camera.calls, 0)

    def test_scene_confirmation_expires_when_inventory_changes(self) -> None:
        self._save_drive_scene(["钥匙"])
        matched = self.app.match_habit_scene("我要出门")
        self.app.slots[3]["quantity"] -= 1
        self.app.slots[3]["item_revision"] += 1

        with self.assertRaisesRegex(ValueError, "库存或位置已变化"):
            self.app.open_habit_scene({"plan_id": matched["plan_id"], "event_id": "scene-stale-1",
                                      "confirmed_by_user": True})
        self.assertEqual(self.hardware.opens, [])

    def test_ambiguous_scene_location_is_never_selected(self) -> None:
        self._save_drive_scene(["公司卡"])
        self.app.slots[1].update({"tracked_item": "公司卡", "item": "公司卡", "quantity": 1})
        self.app.slots[2].update({"tracked_item": "公司卡", "item": "公司卡", "quantity": 1})

        result = self.app.match_habit_scene("我要出门")

        self.assertEqual(result["suggestions"][0]["status"], "ambiguous_location")
        self.assertEqual(result["suggestions"][0]["candidates"], [1, 2])
        self.assertIsNone(result["plan_id"])
        self.assertEqual(self.hardware.opens, [])

    def test_equal_scene_trigger_matches_are_not_guessed(self) -> None:
        self.habit_memory.replace({
            "wakeName": "",
            "routines": [
                {"id": "one", "name": "场景一", "triggers": ["我要出门"], "items": ["钥匙"]},
                {"id": "two", "name": "场景二", "triggers": ["我要出门"], "items": ["公司卡"]},
            ],
        }, expected_revision=0)

        self.assertIsNone(self.app.match_habit_scene("我要出门"))
        self.assertEqual(self.hardware.opens, [])

    def test_partial_item_name_match_is_a_clarification_not_an_open_target(self) -> None:
        self._save_drive_scene(["钥匙"])
        self.app.slots[3].update({"item": "车钥匙", "tracked_item": "车钥匙", "quantity": 1})

        result = self.app.match_habit_scene("我要出门")

        self.assertEqual(result["suggestions"][0]["status"], "ambiguous_location")
        self.assertEqual(result["suggestions"][0]["candidate_items"], ["车钥匙"])
        self.assertIsNone(result["plan_id"])
        self.assertEqual(self.hardware.opens, [])

    def test_negative_and_question_scene_phrases_do_not_match(self) -> None:
        self._save_drive_scene(["钥匙"])

        self.assertIsNone(self.app.match_habit_scene("我不出门"))
        self.assertIsNone(self.app.match_habit_scene("我要出门吗？"))
        self.assertIn(self.app.command("我不出门")["intent"], {"unknown", "clarify"})
        self.assertEqual(self.hardware.opens, [])

    def test_scene_partial_hardware_failure_reports_unknown_and_continues_without_taking(self) -> None:
        self._save_drive_scene(["钥匙", "公司卡"])
        self.app.slots[2].update({"item": "公司卡", "tracked_item": "公司卡", "quantity": 1})
        original_open = self.hardware.open_door

        def fail_company_card(slot: int) -> dict:
            if slot == 2:
                self.hardware.opens.append(slot)
                raise OSError("simulated serial timeout")
            return original_open(slot)

        self.hardware.open_door = fail_company_card  # type: ignore[method-assign]
        matched = self.app.match_habit_scene("我要出门")
        result = self.app.open_habit_scene({"plan_id": matched["plan_id"], "event_id": "scene-partial-1",
                                            "confirmed_by_user": True})

        self.assertEqual([row["status"] for row in result["doors"]], ["unknown", "opened"])
        self.assertIsNone(result["doors"][0]["open"])
        self.assertEqual(self.app.slots[3]["quantity"], 2)
        self.assertEqual(self.app.slots[2]["quantity"], 1)
        self.assertFalse(any(row.get("operation") == "take" for row in self.app.history))
        self.assertEqual(self.camera.calls, 0)

    def test_scene_memory_survives_backend_restart(self) -> None:
        self._save_drive_scene(["钥匙", "公司卡"])

        restarted = locker_backend.HabitMemory(self.data_dir / "habit_memory.json")

        self.assertEqual(restarted.get()["habits"]["routines"][0]["name"], "开车去公司")
        self.assertEqual(restarted.get()["habits"]["routines"][0]["items"], ["钥匙", "公司卡"])

    def test_camera_failure_does_not_roll_back_confirmed_inventory_take(self) -> None:
        failing_camera = FakeCamera(RuntimeError("fake camera unavailable"))
        replacement = locker_backend.FaceMemory(self.data_dir / "failing-camera", failing_camera)
        replacement.configure(True)
        self.addCleanup(replacement.cleanup_stop.set)
        patcher = mock.patch.object(locker_backend, "face_memory", replacement)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.app.confirm_inventory({
            "operation": "take", "slot": 3, "item": "钥匙", "quantity": 1,
        }, user_confirmed=True)

        self.assertTrue(failing_camera.called.wait(2))
        self.assertEqual(self.app.slots[3]["quantity"], 1)
        deadline = time.monotonic() + 3
        records = []
        while time.monotonic() < deadline:
            records = replacement.list_records()
            if records and records[0].get("status") == "failed":
                break
            time.sleep(0.01)
        self.assertTrue(records)
        self.assertEqual(records[0]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
