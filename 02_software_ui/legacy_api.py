"""Compatibility API for the legacy HackFlows/PineaCam mobile client.

This adapter keeps the current LockerApp as the source of truth while exposing
 the older HTTP contract used by the APK from HackFlows_old.zip. It deliberately
 does not turn an inventory update into a door command: current safety rules
 require an explicit door request and a separate user confirmation for taking
 an item out.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit


class LegacySerialQueue:
    """Small durable JSON queue for the old /serial/* polling contract."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.events: list[dict[str, Any]] = []
        self.next_id = 1
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            events = data.get("events", []) if isinstance(data, dict) else []
            if isinstance(events, list):
                self.events = [event for event in events if isinstance(event, dict)]
            ids = [int(event.get("id", 0)) for event in self.events if str(event.get("id", "")).isdigit()]
            self.next_id = max(ids, default=0) + 1
        except (FileNotFoundError, OSError, ValueError, TypeError):
            self.events = []
            self.next_id = 1

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"events": self.events[-2000:]}, ensure_ascii=False, indent=2)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, self.path)

    def enqueue(self, payload: dict[str, Any]) -> int:
        with self.lock:
            event_id = self.next_id
            self.next_id += 1
            created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.events.append({
                "id": event_id,
                "payload": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                "created_at": created_at,
                "delivered_at": None,
                "failed_at": None,
                "reply_hex": None,
                "failure_reason": None,
            })
            self._persist()
            return event_id

    def pending(self) -> int:
        with self.lock:
            return sum(1 for event in self.events
                       if event.get("delivered_at") is None and event.get("failed_at") is None)

    def next(self) -> dict[str, Any] | None:
        with self.lock:
            for event in self.events:
                if event.get("delivered_at") is None and event.get("failed_at") is None:
                    return {"id": int(event["id"]), "payload": str(event["payload"])}
        return None

    def _find(self, event_id: int) -> dict[str, Any]:
        for event in self.events:
            if int(event.get("id", 0)) == event_id:
                return event
        raise ValueError("serial event was not found")

    def acknowledge(self, event_id: int, reply_hex: str | None = None) -> None:
        with self.lock:
            event = self._find(event_id)
            if event.get("delivered_at") is None and event.get("failed_at") is None:
                event["delivered_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                event["reply_hex"] = reply_hex
                self._persist()

    def fail(self, event_id: int, reason: str) -> None:
        with self.lock:
            event = self._find(event_id)
            if event.get("delivered_at") is None and event.get("failed_at") is None:
                event["failed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                event["failure_reason"] = reason[:240]
                self._persist()

    def wait(self, event_id: int, timeout_seconds: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_seconds
        while True:
            with self.lock:
                event = self._find(event_id)
                payload = json.loads(str(event["payload"]))
                if event.get("delivered_at") is not None:
                    return {
                        "ok": True,
                        "serial": "delivered",
                        "reply_received": True,
                        "payload": payload,
                        "reply_hex": event.get("reply_hex"),
                    }
                if event.get("failed_at") is not None:
                    return {
                        "ok": False,
                        "serial": "failed",
                        "reply_received": False,
                        "payload": payload,
                        "error": event.get("failure_reason") or "ESP32 未回复",
                    }
            if time.monotonic() >= deadline:
                return {
                    "ok": False,
                    "serial": "pending",
                    "reply_received": False,
                    "payload": payload,
                }
            time.sleep(0.05)


class LegacyApiHandler(BaseHTTPRequestHandler):
    server_version = "HackFlowsLegacyApi/1.0"

    @property
    def locker_app(self) -> Any:
        return self.server.locker_app  # type: ignore[attr-defined]

    @property
    def queue(self) -> LegacySerialQueue:
        return self.server.serial_queue  # type: ignore[attr-defined]

    @property
    def face_memory(self) -> Any:
        return getattr(self.server, "face_memory", None)

    def _send_json(self, status: int, body: Any) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if length <= 0 or length > 16_384:
            raise ValueError("Request body must be between 1 and 16384 bytes")
        try:
            value = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Request body must be valid UTF-8 JSON") from exc
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object")
        return value

    @staticmethod
    def _positive_int(value: Any, field: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{field} must be a positive integer")
        return value

    @classmethod
    def _box(cls, value: Any) -> int:
        box = cls._positive_int(value, "box")
        if box > 4:
            raise ValueError("box must be between 1 and 4 for the ESP32 cabinet protocol")
        return box

    @classmethod
    def _boxes(cls, value: Any) -> list[int]:
        if not isinstance(value, list) or not value or len(value) > 4:
            raise ValueError("boxes must be a list containing 1 to 4 door numbers")
        boxes = [cls._box(item) for item in value]
        if len(set(boxes)) != len(boxes):
            raise ValueError("door numbers must not contain duplicates")
        return boxes

    @staticmethod
    def _event_time(value: Any) -> str:
        if value is None:
            return datetime.now(timezone.utc).isoformat(timespec="seconds")
        if not isinstance(value, str):
            raise ValueError("time must be a timestamp string")
        try:
            parsed = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        except ValueError as exc:
            raise ValueError("time must use YYYY-MM-DD HH:mm:ss") from exc
        return parsed.replace(tzinfo=timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _display_time(value: Any) -> str:
        if not value:
            return ""
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return str(value)

    def _inventory_rows(self, box: int | None = None) -> list[dict[str, Any]]:
        inventory = self.locker_app.pineacam_inventory()
        rows = []
        for raw_box, data in inventory.items():
            current_box = int(raw_box)
            if box is not None and current_box != box:
                continue
            quantity = int(data.get("quantity", 0))
            name = str(data.get("item", "")).strip()
            if not name or quantity <= 0:
                continue
            rows.append({
                "box": current_box,
                "name": name,
                "quantity": quantity,
                "time": self._display_time(data.get("updated_at", "")),
            })
        return sorted(rows, key=lambda row: (row["box"], row["name"]))

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        if parsed.path == "/health":
            snapshot = self.locker_app.state()
            self._send_json(200, {
                "ok": True,
                "service": "hackflows-smart-ai-locker-legacy-api",
                "storage": "current-locker-json",
                "serial_pending": self.queue.pending(),
                "hardware_mode": snapshot.get("hardware_mode", "unknown"),
                "alerts": snapshot.get("alerts", []),
                "doors": snapshot.get("doors", {}),
                "photo_capture": self.face_memory.status() if self.face_memory else None,
                "notice": "旧版 API 兼容层；库存取出仍需明确确认，库存更新不会自动开门。",
            })
            return
        if parsed.path == "/status":
            snapshot = self.locker_app.state()
            self._send_json(200, {
                "ok": True,
                "hardware_mode": snapshot.get("hardware_mode", "unknown"),
                "protocol": snapshot.get("protocol"),
                "serial_port": snapshot.get("serial_port"),
                "serial_baud": snapshot.get("serial_baud"),
                "doors": snapshot.get("doors", {}),
                "alerts": snapshot.get("alerts", []),
                "photo_capture": self.face_memory.status() if self.face_memory else None,
            })
            return
        if parsed.path == "/records":
            self._send_json(200, {"ok": True, "records": self.locker_app.search_memory()[:200]})
            return
        if parsed.path == "/reminders":
            snapshot = self.locker_app.state()
            self._send_json(200, {
                "ok": True,
                "alerts": snapshot.get("alerts", []),
                "slots": snapshot.get("slots", {}),
                "door_alert_after_seconds": snapshot.get("door_alert_after_seconds"),
            })
            return
        if parsed.path == "/face-records":
            if self.face_memory is None:
                self._send_json(503, {"ok": False, "error": "抓拍服务未挂载"})
                return
            records = self.face_memory.list_records()
            # FaceMemory also serves the web API, whose image path starts with /api.
            # Rewrite it for this 8765 compatibility server so the phone can read it.
            for record in records:
                record["images"] = [
                    str(image).replace("/api/face-records/", "/face-records/", 1)
                    for image in record.get("images", [])
                ]
            self._send_json(200, {
                "ok": True,
                "records": records,
                "config": self.face_memory.status(),
            })
            return
        image_match = re.fullmatch(r"/face-records/([a-f0-9]{32})/image/(\d+)", parsed.path)
        if image_match:
            if self.face_memory is None:
                self._send_json(503, {"ok": False, "error": "抓拍服务未挂载"})
                return
            image = self.face_memory.image(image_match.group(1), int(image_match.group(2)))
            if image is None:
                self._send_json(404, {"ok": False, "error": "照片不存在或已过期"})
            else:
                raw = image
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(raw)
            return
        if parsed.path == "/serial/next":
            event = self.queue.next()
            if event is None:
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self._send_json(200, event)
            return
        if parsed.path == "/inventory":
            query = parse_qs(parsed.query)
            try:
                box = self._box(int(query["box"][0])) if query.get("box") else None
                self._send_json(200, self._inventory_rows(box))
            except (TypeError, ValueError) as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            return
        self._send_json(404, {"ok": False, "error": "Not found"})

    def _update_inventory(self, payload: dict[str, Any]) -> None:
        box = self._box(payload.get("box"))
        quantity = self._positive_int(payload.get("quantity"), "quantity")
        status = payload.get("status")
        name = payload.get("name")
        if status not in {"in", "out"}:
            raise ValueError("status must be 'in' or 'out'")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
            raise ValueError("name must be a non-empty string of at most 120 characters")
        occurred_at = self._event_time(payload.get("time"))
        result = self.locker_app.confirm_inventory(
            {
                "operation": "store" if status == "in" else "take",
                "slot": box,
                "item": name.strip(),
                "quantity": quantity,
            },
            source="旧版手机接口·用户确认",
            occurred_at=occurred_at,
            photo_event="legacy_app_confirmed_take",
            user_confirmed=(status == "out"),
        )
        event = result.get("event", {})
        with self.locker_app.lock:
            remaining = int(self.locker_app.slots[box].get("quantity", 0))
        self._send_json(200, {
            "ok": True,
            "box": box,
            "name": name.strip(),
            "quantity": remaining,
            "serial": "not_queued",
            "operation_id": event.get("id"),
            "photo_status": (result.get("face_record") or {}).get("status") if status == "out" else None,
            "notice": "库存已更新；按当前安全规则，存取接口不会自动开门。",
        })

    def _queue_doors(self, payload: dict[str, Any], action: str) -> None:
        boxes = self._boxes(payload.get("boxes"))
        event_ids = [self.queue.enqueue({
            "action": action,
            "box": box,
            "source": "legacy_android_api",
        }) for box in boxes]
        self.locker_app.log("legacy_command_queued", f"旧版接口已排队：{action} {boxes}", boxes=boxes, action=action)
        self._send_json(200, {
            "ok": True,
            "serial": "queued",
            "action": action,
            "boxes": boxes,
            "serial_event_ids": event_ids,
            "notice": "已进入兼容队列，实际门状态需由 CAM/ESP32 回报确认。",
        })

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        supported = {
            "/inventory", "/inventory/query", "/inventory/update",
            "/doors/open", "/doors/close",
            "/serial/ack", "/serial/fail", "/serial/wait",
            "/inventory/reminders", "/face-recording/config", "/face-records/delete",
            "/command",
        }
        if path not in supported:
            self._send_json(404, {"ok": False, "error": "Not found"})
            return
        try:
            payload = self._read_json()
            if path == "/command":
                text = payload.get("text")
                if not isinstance(text, str) or not text.strip() or len(text) > 1000:
                    raise ValueError("text 必须是 1-1000 个字符")
                result = self.locker_app.command(text.strip(), offline_only=True)
                state = result.get("state", self.locker_app.state())
                response = {
                    "ok": True,
                    "intent": result.get("intent", "clarify"),
                    "slot": result.get("slot"),
                    "reply": result.get("reply", "需要进一步确认。"),
                    "hardware_mode": state.get("hardware_mode", "unknown"),
                    "hardware": result.get("hardware"),
                    "state": state,
                }
                for key in ("routine", "suggestions", "habit_revision", "plan_id", "summary",
                            "door_actions_allowed"):
                    if key in result:
                        response[key] = result[key]
                self._send_json(200, response)
                return
            if path in {"/inventory", "/inventory/update"}:
                self._update_inventory(payload)
                return
            if path == "/inventory/reminders":
                self._send_json(200, self.locker_app.set_inventory_reminders(payload))
                return
            if path == "/face-recording/config":
                if self.face_memory is None:
                    self._send_json(503, {"ok": False, "error": "抓拍服务未挂载"})
                    return
                enabled = payload.get("enabled")
                if type(enabled) is not bool:
                    raise ValueError("enabled must be a boolean")
                self._send_json(200, {"ok": True, "config": self.face_memory.configure(enabled)})
                return
            if path == "/face-records/delete":
                if self.face_memory is None:
                    self._send_json(503, {"ok": False, "error": "抓拍服务未挂载"})
                    return
                record_id = payload.get("record_id")
                if not isinstance(record_id, str) or not re.fullmatch(r"[a-f0-9]{32}", record_id):
                    raise ValueError("record_id 无效")
                if not self.face_memory.delete(record_id):
                    self._send_json(404, {"ok": False, "error": "记录不存在或已过期"})
                    return
                self._send_json(200, {"ok": True, "deleted": True})
                return
            if path == "/inventory/query":
                requested = payload.get("box")
                box = self._box(requested) if requested is not None else None
                self._send_json(200, self._inventory_rows(box))
                return
            if path == "/doors/open":
                self._queue_doors(payload, "open_door")
                return
            if path == "/doors/close":
                self._queue_doors(payload, "close_door")
                return
            if path == "/serial/ack":
                event_id = self._positive_int(payload.get("id"), "id")
                reply_hex = payload.get("reply_hex")
                if reply_hex is not None and (not isinstance(reply_hex, str) or len(reply_hex) > 64):
                    raise ValueError("reply_hex must be a short string")
                self.queue.acknowledge(event_id, reply_hex)
                self._send_json(200, {"ok": True})
                return
            if path == "/serial/fail":
                event_id = self._positive_int(payload.get("id"), "id")
                reason = payload.get("error", "ESP32 未回复")
                if not isinstance(reason, str) or not reason.strip():
                    raise ValueError("error must be a non-empty string")
                self.queue.fail(event_id, reason)
                self._send_json(200, {"ok": True})
                return
            event_ids = payload.get("serial_event_ids")
            if event_ids is not None:
                if not isinstance(event_ids, list) or not event_ids or len(event_ids) > 4:
                    raise ValueError("serial_event_ids must contain 1 to 4 event ids")
                ids = [self._positive_int(value, "serial_event_ids") for value in event_ids]
                timeout_value = payload.get("timeout_seconds", 10)
                if isinstance(timeout_value, bool) or not isinstance(timeout_value, (int, float)) or timeout_value < 0:
                    raise ValueError("timeout_seconds must be non-negative")
                timeout = min(float(timeout_value), 15.0)
                deadline = time.monotonic() + timeout
                results = []
                for event_id in ids:
                    results.append(self.queue.wait(event_id, max(0.0, deadline - time.monotonic())))
                all_replied = all(row.get("reply_received") for row in results)
                pending = any(row.get("serial") == "pending" for row in results)
                self._send_json(200, {
                    "ok": all_replied,
                    "serial": "delivered" if all_replied else "pending" if pending else "failed",
                    "all_replied": all_replied,
                    "results": results,
                })
                return
            event_id = self._positive_int(payload.get("serial_event_id"), "serial_event_id")
            timeout_value = payload.get("timeout_seconds", 10)
            if isinstance(timeout_value, bool) or not isinstance(timeout_value, (int, float)) or timeout_value < 0:
                raise ValueError("timeout_seconds must be non-negative")
            self._send_json(200, self.queue.wait(event_id, min(float(timeout_value), 15.0)))
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})

    def log_message(self, fmt: str, *args: Any) -> None:
        return


def create_legacy_server(host: str, port: int, locker_app: Any, queue_path: Path,
                         face_memory: Any = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), LegacyApiHandler)
    server.locker_app = locker_app  # type: ignore[attr-defined]
    server.serial_queue = LegacySerialQueue(queue_path)  # type: ignore[attr-defined]
    server.face_memory = face_memory  # type: ignore[attr-defined]
    return server
