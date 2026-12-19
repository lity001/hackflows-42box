#!/usr/bin/env python3
"""Local inventory API and HTTP tools for O5 Harness."""

from __future__ import annotations

import json
import os
import time
import urllib.parse
import sqlite3
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import mindbox


def default_db_path() -> str:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
        return str(base / "PineaCam" / "inventory.db")
    return "/var/lib/pineacam-cabinet/inventory.db"


HOST = os.environ.get("CABINET_BRIDGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("CABINET_BRIDGE_PORT", "8765"))
DB_PATH = os.environ.get("CABINET_DB_PATH", default_db_path())


def connect_db() -> sqlite3.Connection:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS inventory (
            box INTEGER NOT NULL,
            name TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK(quantity > 0),
            time TEXT NOT NULL,
            PRIMARY KEY (box, name)
        )
        """
    )
    tables = {
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    if "bluetooth_outbox" in tables and "serial_outbox" not in tables:
        connection.execute("ALTER TABLE bluetooth_outbox RENAME TO serial_outbox")
    else:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS serial_outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL,
                delivered_at TEXT,
                reply_hex TEXT,
                failed_at TEXT,
                failure_reason TEXT
            )
            """
        )
    columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(serial_outbox)")
    }
    if "reply_hex" not in columns:
        connection.execute("ALTER TABLE serial_outbox ADD COLUMN reply_hex TEXT")
    if "failed_at" not in columns:
        connection.execute("ALTER TABLE serial_outbox ADD COLUMN failed_at TEXT")
    if "failure_reason" not in columns:
        connection.execute("ALTER TABLE serial_outbox ADD COLUMN failure_reason TEXT")
    if "available_at" not in columns:
        connection.execute(
            "ALTER TABLE serial_outbox ADD COLUMN available_at REAL NOT NULL DEFAULT 0"
        )
    if "auto_close_box" not in columns:
        connection.execute("ALTER TABLE serial_outbox ADD COLUMN auto_close_box INTEGER")
    if "bluetooth_outbox" in tables and "serial_outbox" in tables:
        connection.execute(
            """
            INSERT OR IGNORE INTO serial_outbox (id, payload, created_at, delivered_at)
            SELECT id, payload, created_at, delivered_at FROM bluetooth_outbox
            """
        )
        connection.execute("DROP TABLE bluetooth_outbox")
    mindbox.ensure_schema(connection)
    return connection


def list_inventory(box: int | None) -> list[dict[str, Any]]:
    with closing(connect_db()) as connection, connection:
        if box is None:
            rows = connection.execute(
                "SELECT box, name, quantity, time FROM inventory ORDER BY box, name"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT box, name, quantity, time FROM inventory "
                "WHERE box = ? ORDER BY name",
                (box,),
            ).fetchall()
        return [dict(row) for row in rows]


AUTO_CLOSE_SECONDS = 10


def cancel_pending_auto_close(
    connection: sqlite3.Connection,
    box: int,
    event_time: str,
) -> None:
    connection.execute(
        "UPDATE serial_outbox SET failed_at = ?, failure_reason = ? "
        "WHERE auto_close_box = ? AND delivered_at IS NULL AND failed_at IS NULL",
        (event_time, "Cancelled by a newer door command", box),
    )


def update_inventory(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    box = positive_int(payload.get("box"), "box")
    if box > 4:
        raise ValueError("box must be between 1 and 4 for the ESP32 cabinet protocol")
    quantity = positive_int(payload.get("quantity"), "quantity")
    status = payload.get("status")
    name = payload.get("name")
    event_time = payload.get("time")
    open_door = payload.get("open_door", True)
    observed = payload.get("observed", False)
    if status not in ("in", "out"):
        raise ValueError("status must be 'in' or 'out'")
    if not isinstance(open_door, bool):
        raise ValueError("open_door must be a boolean")
    if not isinstance(observed, bool):
        raise ValueError("observed must be a boolean")
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError("name must be a non-empty string of at most 120 characters")
    if event_time is None:
        event_time = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    elif not isinstance(event_time, str):
        raise ValueError("time must be a timestamp string")
    else:
        try:
            event_time = datetime.strptime(
                event_time, "%Y-%m-%d %H:%M:%S"
            ).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError as exc:
            raise ValueError("time must use YYYY-MM-DD HH:mm:ss") from exc

    name = name.strip()
    with closing(connect_db()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT quantity FROM inventory WHERE box = ? AND name = ?",
            (box, name),
        ).fetchone()
        current = row["quantity"] if row else 0
        if status == "out" and quantity > current:
            return 409, {
                "ok": False,
                "error": f"Only {current} item(s) are recorded in box {box}",
            }

        remaining = current + quantity if status == "in" else current - quantity
        if remaining == 0:
            connection.execute(
                "DELETE FROM inventory WHERE box = ? AND name = ?",
                (box, name),
            )
        else:
            connection.execute(
                """
                INSERT INTO inventory (box, name, quantity, time)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(box, name) DO UPDATE SET
                    quantity = excluded.quantity,
                    time = excluded.time
                """,
                (box, name, remaining, event_time),
            )
        event_id = None
        if open_door:
            cancel_pending_auto_close(connection, box, event_time)
            event = {
                "box": box,
                "status": status,
                "name": name,
                "quantity": quantity,
                "time": event_time,
            }
            cursor = connection.execute(
                "INSERT INTO serial_outbox (payload, created_at) VALUES (?, ?)",
                (json.dumps(event, ensure_ascii=False), event_time),
            )
            event_id = cursor.lastrowid
        mindbox.apply_inventory_event(
            connection,
            box,
            name,
            status,
            quantity,
            remaining,
            event_time,
            open_door,
            observed,
        )

    result = {
        "ok": True,
        "box": box,
        "name": name,
        "quantity": remaining,
        "serial": "queued" if event_id is not None else "not_queued",
    }
    if event_id is not None:
        result["serial_event_id"] = event_id
    return 200, result


def queue_door_events(boxes: Any, action: str) -> list[int]:
    if action not in ("open_door", "close_door"):
        raise ValueError("action must be 'open_door' or 'close_door'")
    if not isinstance(boxes, list) or not boxes or len(boxes) > 4:
        raise ValueError("boxes must be a list containing 1 to 4 door numbers")
    if any(
        isinstance(box, bool) or not isinstance(box, int) or not 1 <= box <= 4
        for box in boxes
    ):
        raise ValueError("each door number must be an integer from 1 to 4")
    if len(set(boxes)) != len(boxes):
        raise ValueError("door numbers must not contain duplicates")

    created_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    event_ids = []
    with closing(connect_db()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        for box in boxes:
            cancel_pending_auto_close(connection, box, created_at)
            event = {"action": action, "box": box}
            cursor = connection.execute(
                "INSERT INTO serial_outbox (payload, created_at) VALUES (?, ?)",
                (json.dumps(event, ensure_ascii=False), created_at),
            )
            event_ids.append(cursor.lastrowid)
    return event_ids


def queue_door_open_events(boxes: Any) -> list[int]:
    return queue_door_events(boxes, "open_door")


def next_serial_event() -> tuple[int, str] | None:
    with closing(connect_db()) as connection, connection:
        row = connection.execute(
            "SELECT id, payload FROM serial_outbox "
            "WHERE delivered_at IS NULL AND failed_at IS NULL "
            "AND available_at <= ? "
            "ORDER BY id LIMIT 1",
            (time.time(),),
        ).fetchone()
        return (row["id"], row["payload"]) if row else None


def mark_serial_event_delivered(event_id: int) -> None:
    with closing(connect_db()) as connection, connection:
        row = connection.execute(
            "SELECT payload FROM serial_outbox "
            "WHERE id = ? AND delivered_at IS NULL AND failed_at IS NULL",
            (event_id,),
        ).fetchone()
        if row is None:
            return
        cursor = connection.execute(
            "UPDATE serial_outbox SET delivered_at = ? "
            "WHERE id = ? AND delivered_at IS NULL AND failed_at IS NULL",
            (
                datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"),
                event_id,
            ),
        )
        if cursor.rowcount != 1:
            return
        try:
            event = json.loads(row["payload"])
        except (TypeError, json.JSONDecodeError):
            return
        if not isinstance(event, dict) or event.get("action", "open_door") not in (
            "open_door",
            None,
        ):
            return
        box = event.get("box")
        if isinstance(box, bool) or not isinstance(box, int) or not 1 <= box <= 4:
            return
        created_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
        pending_closes = connection.execute(
            "SELECT payload FROM serial_outbox "
            "WHERE id > ? AND auto_close_box IS NULL "
            "AND delivered_at IS NULL AND failed_at IS NULL",
            (event_id,),
        ).fetchall()
        for pending_close in pending_closes:
            try:
                queued_event = json.loads(pending_close["payload"])
            except (TypeError, json.JSONDecodeError):
                continue
            if (
                isinstance(queued_event, dict)
                and queued_event.get("action") == "close_door"
                and queued_event.get("box") == box
            ):
                return

        cancel_pending_auto_close(connection, box, created_at)
        connection.execute(
            "INSERT INTO serial_outbox "
            "(payload, created_at, available_at, auto_close_box) "
            "VALUES (?, ?, ?, ?)",
            (
                json.dumps(
                    {"action": "close_door", "box": box},
                    ensure_ascii=False,
                ),
                created_at,
                time.time() + AUTO_CLOSE_SECONDS,
                box,
            ),
        )


def mark_serial_event_failed(event_id: int, reason: str) -> None:
    with closing(connect_db()) as connection, connection:
        connection.execute(
            "UPDATE serial_outbox SET failed_at = ?, failure_reason = ? "
            "WHERE id = ? AND delivered_at IS NULL AND failed_at IS NULL",
            (
                datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"),
                reason[:240],
                event_id,
            ),
        )


def wait_for_serial_event(event_id: int, timeout_seconds: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while True:
        with closing(connect_db()) as connection, connection:
            row = connection.execute(
                "SELECT payload, delivered_at, failed_at, failure_reason "
                "FROM serial_outbox "
                "WHERE id = ?",
                (event_id,),
            ).fetchone()
        if row is None:
            raise ValueError("serial event was not found")
        event = json.loads(row["payload"])
        if row["delivered_at"] is not None:
            return {
                "ok": True,
                "serial": "delivered",
                "serial_event_id": event_id,
                "box": event.get("box"),
                "action": event.get("action", "open_door"),
                "command_sent": True,
            }
        if row["failed_at"] is not None:
            return {
                "ok": False,
                "serial": "failed",
                "serial_event_id": event_id,
                "box": event.get("box"),
                "action": event.get("action", "open_door"),
                "command_sent": False,
                "error": row["failure_reason"] or "串口控制帧发送失败",
            }
        if time.monotonic() >= deadline:
            return {
                "ok": False,
                "serial": "pending",
                "serial_event_id": event_id,
                "box": event.get("box"),
                "action": event.get("action", "open_door"),
                "command_sent": False,
                "error": "等待 UART 指令发送完成超时",
            }
        time.sleep(0.1)


def wait_for_serial_events(
    event_ids: list[int],
    timeout_seconds: float,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    results = []
    for event_id in event_ids:
        remaining = max(0.0, deadline - time.monotonic())
        results.append(wait_for_serial_event(event_id, remaining))
    all_sent = all(result["serial"] == "delivered" for result in results)
    any_pending = any(result["serial"] == "pending" for result in results)
    return {
        "ok": all_sent,
        "serial": "delivered" if all_sent else "pending" if any_pending else "failed",
        "all_sent": all_sent,
        "results": results,
    }


def positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return value


class Handler(BaseHTTPRequestHandler):
    server_version = "PineaCamCabinetBridge/1.0"

    def send_json(self, status: int, body: Any) -> None:
        encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def read_json(self) -> dict[str, Any]:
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

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/health":
            with closing(connect_db()) as connection, connection:
                pending = connection.execute(
                    "SELECT COUNT(*) FROM serial_outbox "
                    "WHERE delivered_at IS NULL AND failed_at IS NULL"
                ).fetchone()[0]
            self.send_json(200, {
                "ok": True,
                "service": "pineacam-cabinet-bridge",
                "storage": "sqlite",
                "serial_pending": pending,
            })
            return
        if parsed.path == "/serial/next":
            event = next_serial_event()
            if event is None:
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            event_id, payload = event
            self.send_json(200, {"id": event_id, "payload": payload})
            return
        if parsed.path != "/inventory":
            self.send_json(404, {"ok": False, "error": "Not found"})
            return

        query = urllib.parse.parse_qs(parsed.query)
        try:
            box = positive_int(int(query["box"][0]), "box") if query.get("box") else None
            self.send_json(200, list_inventory(box))
        except ValueError as exc:
            self.send_json(400, {
                "ok": False,
                "error": str(exc),
            })
        except sqlite3.Error:
            self.send_json(500, {"ok": False, "error": "Inventory storage error"})

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/mindbox/"):
            if path not in mindbox.ENDPOINTS:
                self.send_json(404, {"ok": False, "error": "Not found"})
                return
            try:
                payload = self.read_json()
                status, result = mindbox.handle_request(path, payload)
                self.send_json(status, result)
            except ValueError as exc:
                self.send_json(400, {"ok": False, "error": str(exc)})
            except sqlite3.Error:
                self.send_json(
                    500,
                    {"ok": False, "error": "Inventory storage error"},
                )
            return
        if path not in (
            "/inventory",
            "/inventory/query",
            "/inventory/update",
            "/doors/open",
            "/doors/close",
            "/serial/ack",
            "/serial/fail",
            "/serial/wait",
        ):
            self.send_json(404, {"ok": False, "error": "Not found"})
            return

        try:
            payload = self.read_json()
            if path == "/serial/ack":
                event_id = positive_int(payload.get("id"), "id")
                mark_serial_event_delivered(event_id)
                self.send_json(200, {"ok": True})
                return
            if path == "/serial/fail":
                event_id = positive_int(payload.get("id"), "id")
                reason = payload.get("error", "UART 指令发送失败")
                if not isinstance(reason, str) or not reason.strip():
                    raise ValueError("error must be a non-empty string")
                mark_serial_event_failed(event_id, reason)
                self.send_json(200, {"ok": True})
                return
            if path == "/serial/wait":
                event_ids = payload.get("serial_event_ids")
                if event_ids is not None:
                    if (
                        not isinstance(event_ids, list)
                        or not event_ids
                        or len(event_ids) > 4
                    ):
                        raise ValueError(
                            "serial_event_ids must contain 1 to 4 event ids"
                        )
                    event_ids = [
                        positive_int(value, "serial_event_ids")
                        for value in event_ids
                    ]
                else:
                    event_id = positive_int(
                        payload.get("serial_event_id"),
                        "serial_event_id",
                    )
                timeout_value = payload.get("timeout_seconds", 10)
                if (
                    isinstance(timeout_value, bool)
                    or not isinstance(timeout_value, (int, float))
                    or timeout_value < 0
                ):
                    raise ValueError("timeout_seconds must be non-negative")
                timeout_seconds = min(float(timeout_value), 15.0)
                if event_ids is not None:
                    self.send_json(
                        200,
                        wait_for_serial_events(event_ids, timeout_seconds),
                    )
                    return
                self.send_json(
                    200,
                    wait_for_serial_event(event_id, timeout_seconds),
                )
                return
            if path == "/doors/open":
                boxes = payload.get("boxes")
                event_ids = queue_door_events(boxes, "open_door")
                self.send_json(
                    200,
                    {
                        "ok": True,
                        "serial": "queued",
                        "action": "open_door",
                        "boxes": boxes,
                        "serial_event_ids": event_ids,
                    },
                )
                return
            if path == "/doors/close":
                boxes = payload.get("boxes")
                event_ids = queue_door_events(boxes, "close_door")
                self.send_json(
                    200,
                    {
                        "ok": True,
                        "serial": "queued",
                        "action": "close_door",
                        "boxes": boxes,
                        "serial_event_ids": event_ids,
                    },
                )
                return
            if path == "/inventory/query":
                requested_box = payload.get("box")
                box = (
                    positive_int(requested_box, "box")
                    if requested_box is not None
                    else None
                )
                self.send_json(200, list_inventory(box))
                return
            status, result = update_inventory(payload)
            self.send_json(status, result)
        except ValueError as exc:
            self.send_json(400, {"ok": False, "error": str(exc)})
        except sqlite3.Error:
            self.send_json(500, {"ok": False, "error": "Inventory storage error"})

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[cabinet-bridge] {self.address_string()} {format % args}")


if __name__ == "__main__":
    print(f"Cabinet bridge listening on http://{HOST}:{PORT}")
    connect_db().close()
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
