"""AI 智能储物柜 MVP 后端。

默认使用模拟硬件。真实联调时可设置 HARDWARE_MODE=serial、SERIAL_PORT 和 SERIAL_BAUD，
并安装 pyserial；业务层不需要修改。
"""
from __future__ import annotations

import json
import hashlib
import hmac
import math
import os
import re
import threading
import tempfile
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

from audio import Microphone, transcribe_wav_bytes
from vision import vision
from protocol import (ACK, CONTROL, ESP32_ACK, ESP32_IDF61_PROTOCOL, KEEP, LED_OFF, LED_ON,
                         PINEA_PROTOCOL, QUERY, STATUS, build_frame, validate_reply)
from pineacam_api import PineaChatCompletions, PineaModelConfig
from face_memory import FaceMemory
from habit_memory import HabitConflictError, HabitMemory
from legacy_api import create_legacy_server

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
DATA_DIR = Path(os.getenv("LOCKER_DATA_DIR", str(ROOT / "data"))).expanduser()
STATE_FILE = DATA_DIR / "locker_state.json"
HABIT_MEMORY_FILE = DATA_DIR / "habit_memory.json"
PINEACAM_MEMORY_FILE = Path(os.getenv("PINEACAM_MEMORY_FILE", str(DATA_DIR / "locker_memory.json"))).expanduser()
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))
AGENT_HOST = os.getenv("AGENT_HOST", "127.0.0.1")
AGENT_PORT = int(os.getenv("AGENT_PORT", "8134"))
AGENT_API_TOKEN = os.getenv("AGENT_API_TOKEN", "").strip()
LEGACY_API_ENABLED = os.getenv("LEGACY_API_ENABLED", "1").lower() not in {"0", "false", "no"}
LEGACY_HOST = os.getenv("LEGACY_HOST", "127.0.0.1")
LEGACY_PORT = int(os.getenv("LEGACY_PORT", "8765"))
LEGACY_QUEUE_FILE = DATA_DIR / "legacy_serial_queue.json"
AGENT_SOURCE = "Agent 视觉模块报告（未经柜内传感器二次验证）"


def frame(message_type: int, slot: int, door: int, lamp: int) -> str:
    return " ".join(f"{b:02X}" for b in build_frame(message_type, slot, door, lamp))


class HardwareAdapter:
    def query_door(self, slot: int) -> dict[str, Any]:
        raise NotImplementedError

    def open_door(self, slot: int) -> dict[str, Any]:
        raise NotImplementedError

    def close_door(self, slot: int) -> dict[str, Any]:
        raise NotImplementedError


class SimulatedHardwareAdapter(HardwareAdapter):
    def __init__(self, doors: dict[int, bool]):
        self.doors = doors
        self.last_check: dict[str, Any] = {
            "protocol_version": "pinea-7byte-v1", "slot": None, "port": None, "baud": None,
            "sent_frame": None, "received_frame": None, "ack_frame": None, "status_frame": None,
            "ack_valid": None, "status_valid": None, "door_sensor_status": "模拟状态",
            "error_reason": "模拟硬件模式；未连接实体设备",
        }

    def diagnostics(self) -> dict[str, Any]:
        return {**self.last_check}

    def _record_check(self, slot: int, sent: bytes, *, ack: bytes | None,
                      status: bytes, door: bool) -> None:
        status_hex = " ".join(f"{b:02X}" for b in status)
        ack_hex = " ".join(f"{b:02X}" for b in ack) if ack else None
        self.last_check = {
            "protocol_version": "pinea-7byte-v1", "slot": slot, "port": None, "baud": None,
            "sent_frame": " ".join(f"{b:02X}" for b in sent),
            "received_frame": ack_hex or status_hex, "ack_frame": ack_hex,
            "status_frame": status_hex, "ack_valid": True if ack else None,
            "status_valid": True, "door_sensor_status": "模拟开" if door else "模拟关",
            "error_reason": "模拟回包有效；不是实体硬件验证",
        }

    def query_door(self, slot: int) -> dict[str, Any]:
        request = build_frame(QUERY, slot, 0, 0)
        status = build_frame(STATUS, slot, int(self.doors[slot]), 0)
        self._record_check(slot, request, ack=None, status=status, door=self.doors[slot])
        return {"slot": slot, "open": self.doors[slot], "hardware": "sim",
                "protocol": "pinea-7byte-v1", "sent_frame": " ".join(f"{b:02X}" for b in request),
                "status_frame": " ".join(f"{b:02X}" for b in status), "ack_frame": None,
                "confirmed": True}

    def open_door(self, slot: int) -> dict[str, Any]:
        request = build_frame(CONTROL, slot, 1, KEEP)
        self.doors[slot] = True
        ack = build_frame(ACK, slot, 1, KEEP)
        status = build_frame(STATUS, slot, 1, 0)
        self._record_check(slot, request, ack=ack, status=status, door=True)
        return {"slot": slot, "open": True, "hardware": "sim", "protocol": "pinea-7byte-v1",
                "sent_frame": " ".join(f"{b:02X}" for b in request),
                "ack_frame": " ".join(f"{b:02X}" for b in ack),
                "status_frame": " ".join(f"{b:02X}" for b in status), "confirmed": True}

    def close_door(self, slot: int) -> dict[str, Any]:
        request = build_frame(CONTROL, slot, 0, KEEP)
        self.doors[slot] = False
        ack = build_frame(ACK, slot, 0, KEEP)
        status = build_frame(STATUS, slot, 0, 0)
        self._record_check(slot, request, ack=ack, status=status, door=False)
        return {"slot": slot, "open": False, "hardware": "sim", "protocol": "pinea-7byte-v1",
                "sent_frame": " ".join(f"{b:02X}" for b in request),
                "ack_frame": " ".join(f"{b:02X}" for b in ack),
                "status_frame": " ".join(f"{b:02X}" for b in status), "confirmed": True}


class SerialHardwareAdapter(HardwareAdapter):
    """串口适配器：候选状态协议或 ESP-IDF 6.1 控制专用协议。"""

    def __init__(self, port: str, baud: int, doors: dict[int, bool | None], protocol_name: str = PINEA_PROTOCOL):
        self.serial = None
        if protocol_name not in {PINEA_PROTOCOL, ESP32_IDF61_PROTOCOL}:
            raise ValueError(f"不支持的 SERIAL_PROTOCOL：{protocol_name}")
        self.protocol_name = protocol_name
        self.supports_status = protocol_name == PINEA_PROTOCOL
        self.connection_error: str | None = None
        self.doors = doors
        self._io_lock = threading.RLock()
        self.port = port
        self.baud = baud
        self.last_check: dict[str, Any] = {
            "protocol_version": self.protocol_name, "slot": None, "port": port, "baud": baud,
            "sent_frame": None, "received_frame": None, "ack_frame": None, "status_frame": None,
            "ack_valid": None, "status_valid": None, "door_sensor_status": "未知",
            "error_reason": "尚未收到有效设备回包",
        }
        try:
            import serial  # type: ignore
            self.serial = serial.Serial(port, baudrate=baud, timeout=1)
        except ImportError:
            self.connection_error = "未安装 pyserial；请运行 python -m pip install -r requirements.txt"
        except Exception as exc:
            self.connection_error = f"串口打开失败：{exc}"
        if self.connection_error:
            self.last_check["error_reason"] = self.connection_error

    def diagnostics(self) -> dict[str, Any]:
        with self._io_lock:
            return {**self.last_check}

    @staticmethod
    def _hex(packet: bytes) -> str:
        return " ".join(f"{b:02X}" for b in packet)

    def _exchange(self, request: bytes, expected_kind: int, slot: int) -> tuple[bytes, Any]:
        packet = b""
        self.last_check = {
            "protocol_version": self.protocol_name, "slot": slot, "port": self.port, "baud": self.baud,
            "sent_frame": self._hex(request), "received_frame": None, "ack_frame": None,
            "status_frame": None, "ack_valid": None, "status_valid": None,
            "door_sensor_status": "未知", "error_reason": "等待设备回包",
        }
        try:
            if self.serial is None:
                raise OSError(self.connection_error or "串口不可用")
            with self._io_lock:
                self.serial.reset_input_buffer()
                written = self.serial.write(request)
                if written != len(request):
                    raise OSError(f"串口只发送了 {written}/{len(request)} 字节")
                self.serial.flush()
                window = bytearray()
                while True:
                    byte = self.serial.read(1)
                    if not byte:
                        raise TimeoutError("等待 ESP32 回包超时，门状态未知")
                    window.extend(byte)
                    if len(window) > 2:
                        del window[:-2]
                    if bytes(window) == b"\xFE\xEF":
                        packet = bytes(window) + self.serial.read(5)
                        break
                if len(packet) != 7:
                    raise TimeoutError("ESP32 回包长度不足，门状态未知")
            reply = validate_reply(packet, expected_kind=expected_kind, slot=slot,
                                   request=request if expected_kind == ACK else None)
            if expected_kind == STATUS and reply.door not in (0, 1):
                raise ValueError("STATUS 未提供有效门磁状态，门状态未知")
            self.last_check.update({
                "received_frame": self._hex(packet),
                "ack_frame": self._hex(packet) if expected_kind in (ACK, ESP32_ACK) else None,
                "status_frame": self._hex(packet) if expected_kind == STATUS else None,
                "ack_valid": True if expected_kind in (ACK, ESP32_ACK) else None,
                "status_valid": True if expected_kind == STATUS else None,
                "door_sensor_status": ("开" if reply.door else "关") if expected_kind == STATUS else "未知",
                "error_reason": "",
            })
            return packet, reply
        except Exception as exc:
            self.doors[slot] = None
            self.last_check.update({
                "received_frame": self._hex(packet) if packet else None,
                "ack_frame": self._hex(packet) if expected_kind in (ACK, ESP32_ACK) and packet else None,
                "status_frame": self._hex(packet) if expected_kind == STATUS and packet else None,
                "ack_valid": False if expected_kind in (ACK, ESP32_ACK) else None,
                "status_valid": False if expected_kind == STATUS else None,
                "door_sensor_status": "未知", "error_reason": str(exc),
            })
            raise

    def _query(self, slot: int) -> dict[str, Any]:
        if not self.supports_status:
            # ESP-IDF 6.1 固件当前没有 QUERY/STATUS。查询必须保持只读，不能
            # 用控制帧替代查询，也不能把上一次控制 ACK 当成门磁状态。
            with self._io_lock:
                self.doors[slot] = None
                self.last_check = {
                    "protocol_version": self.protocol_name, "slot": slot,
                    "port": self.port, "baud": self.baud,
                    "sent_frame": None, "received_frame": None,
                    "ack_frame": None, "status_frame": None,
                    "ack_valid": None, "status_valid": False,
                    "door_sensor_status": "未知",
                    "error_reason": "ESP-IDF 6.1 固件未实现 QUERY/STATUS 或门磁，查询未发送控制帧",
                }
                return {"slot": slot, "open": None, "hardware": "serial",
                        "protocol": self.protocol_name, "port": self.port, "baud": self.baud,
                        "sent_frame": None, "status_frame": None, "ack_frame": None,
                        "confirmed": False, "status_valid": False,
                        "error_reason": self.last_check["error_reason"]}
        with self._io_lock:
            request = build_frame(QUERY, slot, 0, 0)
            reply_packet, reply = self._exchange(request, STATUS, slot)
            self.doors[slot] = bool(reply.door)
            return {"slot": slot, "open": bool(reply.door), "hardware": "serial",
                    "protocol": self.protocol_name, "port": self.port, "baud": self.baud,
                    "sent_frame": self._hex(request), "status_frame": self._hex(reply_packet),
                    "ack_frame": None, "confirmed": True}

    def query_door(self, slot: int) -> dict[str, Any]:
        return self._query(slot)

    def _control(self, slot: int, door: int) -> dict[str, Any]:
        with self._io_lock:
            if not self.supports_status:
                # 这份固件的灯字段参与 CRC，实际灯光跟随动作；不要使用 KEEP。
                request = build_frame(CONTROL, slot, door, LED_ON if door else LED_OFF)
                ack_packet = b""
                ack_packet, _ = self._exchange(request, ESP32_ACK, slot)
                self.doors[slot] = None
                reason = "收到 AA 控制应答，但 ESP-IDF 6.1 固件未提供门磁 STATUS，实际门状态未知"
                self.last_check.update({
                    "sent_frame": self._hex(request), "received_frame": self._hex(ack_packet),
                    "ack_frame": self._hex(ack_packet), "status_frame": None,
                    "ack_valid": True, "status_valid": False,
                    "door_sensor_status": "未知", "error_reason": reason,
                })
                return {"slot": slot, "open": None, "hardware": "serial",
                        "protocol": self.protocol_name, "port": self.port, "baud": self.baud,
                        "sent_frame": self._hex(request), "ack_frame": self._hex(ack_packet),
                        "status_frame": None, "confirmed": False,
                        "command_accepted": True, "status_valid": False,
                        "error_reason": reason}

            before = self._query(slot)
            request = build_frame(CONTROL, slot, door, KEEP)
            ack_packet = b""
            try:
                ack_packet, _ = self._exchange(request, ACK, slot)
                status = self._query(slot)
            except Exception as exc:
                self.last_check.update({
                    "sent_frame": self._hex(request),
                    "ack_frame": self._hex(ack_packet) if ack_packet else self.last_check.get("ack_frame"),
                    "ack_valid": True if ack_packet else self.last_check.get("ack_valid"),
                    "door_sensor_status": "未知", "error_reason": str(exc),
                })
                self.doors[slot] = None
                raise
            expected = bool(door)
            status["sent_frame"] = self._hex(request)
            status["ack_frame"] = self._hex(ack_packet)
            status["previous_open"] = before["open"]
            status["pre_status_frame"] = before["status_frame"]
            status["confirmed"] = status["open"] == expected
            self.last_check.update({
                "sent_frame": self._hex(request), "received_frame": status["status_frame"],
                "ack_frame": status["ack_frame"], "status_frame": status["status_frame"],
                "ack_valid": True, "status_valid": True,
                "door_sensor_status": "开" if status["open"] else "关",
                "error_reason": "" if status["confirmed"] else f"ACK 有效，但门磁未确认{'打开' if expected else '关闭'}",
            })
            return status

    def open_door(self, slot: int) -> dict[str, Any]:
        return self._control(slot, 1)

    def close_door(self, slot: int) -> dict[str, Any]:
        return self._control(slot, 0)


class LockerApp:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.doors: dict[int, bool | None] = {slot: False for slot in range(1, 5)}
        self.slots: dict[int, dict[str, Any]] = {
            1: {"item": "", "tracked_item": "", "quantity": 0, "category": "", "desc": "", "updated_at": "", "item_revision": 0, "reminders_revision": 0, "low_stock_threshold": 0, "expiry_date": "", "expiry_alert_days": 7},
            2: {"item": "", "tracked_item": "", "quantity": 0, "category": "", "desc": "", "updated_at": "", "item_revision": 0, "reminders_revision": 0, "low_stock_threshold": 0, "expiry_date": "", "expiry_alert_days": 7},
            3: {"item": "钥匙", "tracked_item": "钥匙", "quantity": 1, "category": "日用", "desc": "", "updated_at": "", "item_revision": 0, "reminders_revision": 0, "low_stock_threshold": 0, "expiry_date": "", "expiry_alert_days": 7},
            4: {"item": "", "tracked_item": "", "quantity": 0, "category": "", "desc": "", "updated_at": "", "item_revision": 0, "reminders_revision": 0, "low_stock_threshold": 0, "expiry_date": "", "expiry_alert_days": 7},
        }
        self.action_count = 0
        self.history: list[dict[str, Any]] = []
        self.agent_request_receipts: dict[str, dict[str, Any]] = {}
        self.habit_open_plans: dict[str, dict[str, Any]] = {}
        self.tasks: list[dict[str, Any]] = []
        self.door_expected: dict[int, bool | None] = {slot: None for slot in range(1, 5)}
        self.door_open_since: dict[int, str | None] = {slot: None for slot in range(1, 5)}
        self._door_monitor_last: dict[int, bool | None] = {slot: None for slot in range(1, 5)}
        self._door_mismatch_last: dict[int, tuple[bool, bool] | None] = {slot: None for slot in range(1, 5)}
        self._door_monitor_stop = threading.Event()
        try:
            self.door_alert_after_seconds = max(1, min(86400, int(os.getenv("DOOR_OPEN_ALERT_SECONDS", "60"))))
        except ValueError:
            self.door_alert_after_seconds = 60
        self.semantic_model: PineaChatCompletions | None = None
        if os.getenv("PINEACAM_API_ENABLED", "0").lower() in {"1", "true", "yes"}:
            try:
                self.semantic_model = PineaChatCompletions(PineaModelConfig(
                    os.getenv("PINEACAM_BASE_URL", os.getenv("MAP_BASE_URL", "https://api.modelbest.cn/v1")), os.getenv("PINEACAM_MODEL", ""), os.getenv("PINEACAM_API_KEY", os.getenv("MAP_API_KEY", ""))
                ))
            except ValueError:
                self.log("config", "松果模型 API 环境配置不完整，继续使用本地规则")
        self.nutrition: dict[str, dict[str, Any]] = {}
        self.logs: list[dict[str, Any]] = []
        self._load_persisted_state()
        mode = os.getenv("HARDWARE_MODE", "sim").lower()
        if mode == "serial":
            self.doors = {slot: None for slot in range(1, 5)}
            self.hardware: HardwareAdapter = SerialHardwareAdapter(
                os.getenv("SERIAL_PORT", "COM3"), int(os.getenv("SERIAL_BAUD", "115200")), self.doors,
                os.getenv("SERIAL_PROTOCOL", PINEA_PROTOCOL).strip() or PINEA_PROTOCOL
            )
        else:
            self.hardware = SimulatedHardwareAdapter(self.doors)

    def start_door_monitor(self) -> None:
        threading.Thread(target=self._door_monitor_loop, daemon=True, name="locker-door-monitor").start()

    @staticmethod
    def _timestamp() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _observe_door(self, slot: int, opened: bool | None) -> None:
        self.doors[slot] = opened
        self._door_monitor_last[slot] = opened
        if opened is True:
            if not self.door_open_since.get(slot):
                self.door_open_since[slot] = self._timestamp()
        else:
            self.door_open_since[slot] = None
        expected = self.door_expected.get(slot)
        mismatch = (expected, opened) if expected is not None and opened is not None and expected != opened else None
        if mismatch and self._door_mismatch_last.get(slot) != mismatch:
            self.log("door_mismatch", f"{slot}号门的实际反馈与最近操作目标不一致，请检查", slot=slot,
                     expected_open=expected, actual_open=opened)
        self._door_mismatch_last[slot] = mismatch

    def _door_monitor_loop(self) -> None:
        try:
            interval = max(0.5, min(10.0, float(os.getenv("DOOR_POLL_INTERVAL_SECONDS", "1.0"))))
        except ValueError:
            interval = 1.0
        while not self._door_monitor_stop.wait(interval):
            for slot in range(1, 5):
                try:
                    status = self.hardware.query_door(slot)
                except Exception:
                    with self.lock:
                        if self.doors.get(slot) is not None:
                            self.doors[slot] = None
                            self.log("door_monitor", "门磁查询失败，当前门状态未知", slot=slot)
                        continue
                with self.lock:
                    previous = self.doors.get(slot)
                    self._observe_door(slot, status.get("open"))
                    if previous != status.get("open"):
                        self._persist_state()

    def _load_persisted_state(self) -> None:
        try:
            if STATE_FILE.exists():
                saved = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            elif PINEACAM_MEMORY_FILE.exists():
                saved = json.loads(PINEACAM_MEMORY_FILE.read_text(encoding="utf-8"))
            else:
                return
            saved_slots = saved.get("slots") or saved.get("boxes") or saved.get("inventory") or saved
            for slot in range(1, 5):
                saved_door = saved.get("doors", {}).get(str(slot))
                if isinstance(saved_door, dict):
                    self.doors[slot] = saved_door.get("open") if saved_door.get("open") in (True, False, None) else None
                saved_slot = saved_slots.get(str(slot), saved_slots.get(slot)) if isinstance(saved_slots, dict) else None
                if isinstance(saved_slot, dict):
                    item = str(saved_slot.get("item", ""))
                    occupied = bool(saved_slot.get("occupied", bool(item)))
                    self.slots[slot] = {
                        "item": item if occupied else "",
                        "tracked_item": str(saved_slot.get("tracked_item", item)),
                        "quantity": max(0, int(saved_slot.get("quantity", 1 if occupied else 0))) if occupied else 0,
                        "category": str(saved_slot.get("category", "")),
                        "desc": str(saved_slot.get("desc", "")),
                        "updated_at": str(saved_slot.get("updated_at", "")),
                        "item_revision": max(0, int(saved_slot.get("item_revision", 0))),
                        "reminders_revision": max(0, int(saved_slot.get("reminders_revision", 0))),
                        "low_stock_threshold": max(0, int(saved_slot.get("low_stock_threshold", 0))),
                        "expiry_date": str(saved_slot.get("expiry_date", "")),
                        "expiry_alert_days": max(0, int(saved_slot.get("expiry_alert_days", 7))),
                    }
            self.action_count = max(0, int(saved.get("action_count", 0)))
            history = saved.get("history", [])
            if isinstance(history, list):
                self.history = [row for row in history if isinstance(row, dict)][-2000:]
            receipts = saved.get("agent_request_receipts", {})
            if isinstance(receipts, dict):
                self.agent_request_receipts = {
                    str(key): value for key, value in receipts.items()
                    if isinstance(key, str) and isinstance(value, dict)
                }
            tasks = saved.get("tasks", [])
            if isinstance(tasks, list):
                self.tasks = [row for row in tasks if isinstance(row, dict)][-100:]
            expected = saved.get("door_expected", {})
            opened_since = saved.get("door_open_since", {})
            for slot in range(1, 5):
                target = expected.get(str(slot)) if isinstance(expected, dict) else None
                self.door_expected[slot] = target if target in (True, False) else None
                since = opened_since.get(str(slot)) if isinstance(opened_since, dict) else None
                self.door_open_since[slot] = str(since) if since else None
            nutrition = saved.get("nutrition", {})
            if isinstance(nutrition, dict):
                for name, record in nutrition.items():
                    if isinstance(name, str) and isinstance(record, dict):
                        kcal = float(record.get("kcal_per_100g", -1))
                        if math.isfinite(kcal) and 0 <= kcal <= 1500:
                            self.nutrition[name] = {
                                "kcal_per_100g": kcal,
                                "source": str(record.get("source", ""))[:200],
                                "updated_at": str(record.get("updated_at", "")),
                            }
        except (OSError, ValueError, TypeError, KeyError):
            self.log("state", "本地状态文件无法读取，已使用默认状态")

    def _persist_state(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        state_payload = json.dumps({
            "doors": {str(k): {"open": v} for k, v in self.doors.items()},
            "door_expected": {str(k): v for k, v in self.door_expected.items()},
            "door_open_since": {str(k): v for k, v in self.door_open_since.items()},
            "slots": {str(k): v for k, v in self.slots.items()},
            "action_count": self.action_count,
            "nutrition": self.nutrition,
            "history": self.history[-2000:],
            "agent_request_receipts": self.agent_request_receipts,
            "tasks": self.tasks[-100:],
        }, ensure_ascii=False, indent=2)
        state_tmp = STATE_FILE.with_suffix(".tmp")
        state_tmp.write_text(state_payload, encoding="utf-8")
        os.replace(state_tmp, STATE_FILE)
        memory = {
            str(slot): {
                "box_id": slot,
                "occupied": bool(data.get("item")) and int(data.get("quantity", 0)) > 0,
                "item": str(data.get("item", "")),
                "category": str(data.get("category", "")),
                "desc": str(data.get("desc", "")),
                "updated_at": str(data.get("updated_at", "")),
                "quantity": int(data.get("quantity", 0)),
            }
            for slot, data in self.slots.items()
        }
        PINEACAM_MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        PINEACAM_MEMORY_FILE.write_text(json.dumps(memory, ensure_ascii=False, indent=2), encoding="utf-8")

    def _task_status(self, task: dict[str, Any]) -> str:
        if task.get("status") == "finished":
            return "finished"
        if not task.get("task_done"):
            return "active"
        try:
            unlocked = datetime.fromisoformat(str(task.get("unlock_at", ""))) <= datetime.now(timezone.utc)
        except (TypeError, ValueError):
            unlocked = False
        return "ready" if unlocked else "waiting_time"

    def _active_task(self, slot: int) -> dict[str, Any] | None:
        for task in reversed(self.tasks):
            if int(task.get("slot", 0)) == slot and self._task_status(task) != "finished":
                return task
        return None

    def _alerts(self) -> list[dict[str, Any]]:
        alerts: list[dict[str, Any]] = []
        today = date.today()
        for slot, item in self.slots.items():
            quantity = int(item.get("quantity", 0))
            threshold = int(item.get("low_stock_threshold", 0))
            name = str(item.get("item") or item.get("tracked_item", ""))
            if name and quantity < threshold:
                alerts.append({"type": "low_stock", "slot": slot, "item": name,
                               "message": f"{slot}号格的{name}仅剩{quantity}件，低于提醒值{threshold}，请补充。"})
            expiry = str(item.get("expiry_date", ""))
            if name and expiry:
                try:
                    expiry_day = date.fromisoformat(expiry)
                    days_left = (expiry_day - today).days
                    window = int(item.get("expiry_alert_days", 7))
                    if days_left < 0:
                        text = f"{slot}号格的{name}已于{expiry}过期，请检查。"
                    elif days_left <= window:
                        text = f"{slot}号格的{name}将在{days_left}天后到期（{expiry}），请留意。"
                    else:
                        text = ""
                    if text:
                        alerts.append({"type": "expired" if days_left < 0 else "expiring",
                                       "slot": slot, "item": name, "message": text})
                except ValueError:
                    pass
        for slot, opened in self.doors.items():
            if opened is None:
                if isinstance(self.hardware, SerialHardwareAdapter):
                    alerts.append({"type": "door_unknown", "slot": slot, "message": f"{slot}号门磁状态未知，当前无法核验门状态。"})
                continue
            expected = self.door_expected.get(slot)
            if expected is not None and opened != expected:
                alerts.append({"type": "door_mismatch", "slot": slot,
                               "message": f"{slot}号门实际状态与最近操作记录不一致，请检查。"})
            if opened:
                try:
                    since = datetime.fromisoformat(str(self.door_open_since.get(slot)))
                    seconds = max(0, int((datetime.now(timezone.utc) - since).total_seconds()))
                except (TypeError, ValueError):
                    seconds = 0
                if seconds >= self.door_alert_after_seconds:
                    alerts.append({"type": "door_open_long", "slot": slot,
                                   "message": f"{slot}号门已打开{seconds}秒，请检查是否需要关门。"})
        return alerts

    def state(self) -> dict[str, Any]:
        with self.lock:
            door_open_seconds: dict[str, int | None] = {}
            for slot in range(1, 5):
                since = self.door_open_since.get(slot)
                try:
                    seconds = max(0, int((datetime.now(timezone.utc) - datetime.fromisoformat(str(since))).total_seconds())) if since else None
                except (TypeError, ValueError):
                    seconds = None
                door_open_seconds[str(slot)] = seconds
            task_rows = []
            for task in self.tasks[-100:]:
                row = dict(task)
                row["status"] = self._task_status(task)
                task_rows.append(row)
            return {
                "hardware_mode": "serial" if isinstance(self.hardware, SerialHardwareAdapter) else "sim",
                "protocol": getattr(self.hardware, "protocol_name", PINEA_PROTOCOL),
                "semantic_mode": "model-api" if self.semantic_model else "offline-rules",
                "serial_port": getattr(self.hardware, "port", None),
                "serial_baud": getattr(self.hardware, "baud", None),
                "hardware_check": self.hardware.diagnostics(),
                "doors": {str(k): {"open": v} for k, v in self.doors.items()},
                "door_expected": {str(k): v for k, v in self.door_expected.items()},
                "door_open_seconds": door_open_seconds,
                "door_alert_after_seconds": self.door_alert_after_seconds,
                "slots": {str(k): v.copy() for k, v in self.slots.items()},
                "action_count": self.action_count,
                "nutrition": {name: value.copy() for name, value in self.nutrition.items()},
                "history_count": len(self.history),
                "tasks": task_rows,
                "alerts": self._alerts(),
                "logs": self.logs[-30:],
            }

    def pineacam_status(self) -> dict[str, Any]:
        """Expose PineCam's documented numeric door state (0/1/255)."""
        with self.lock:
            status_code = {slot: 255 if opened is None else int(opened) for slot, opened in self.doors.items()}
            return {
                "protocol": getattr(self.hardware, "protocol_name", PINEA_PROTOCOL),
                "hardware_mode": "serial" if isinstance(self.hardware, SerialHardwareAdapter) else "sim",
                "hardware_check": self.hardware.diagnostics(),
                "doors": {str(slot): {"box_id": slot, "status": code, "open": None if code == 255 else bool(code)}
                          for slot, code in status_code.items()},
                "inventory": self.pineacam_inventory(),
            }

    def pineacam_inventory(self) -> dict[str, dict[str, Any]]:
        with self.lock:
            return {
                str(slot): {
                    "box_id": slot,
                    "occupied": bool(data.get("item")) and int(data.get("quantity", 0)) > 0,
                    "item": str(data.get("item", "")),
                    "category": str(data.get("category", "")),
                    "desc": str(data.get("desc", "")),
                    "updated_at": str(data.get("updated_at", "")),
                    "quantity": int(data.get("quantity", 0)),
                }
                for slot, data in self.slots.items()
            }

    def configure_pineacam_api(self, payload: dict[str, Any]) -> dict[str, Any]:
        enabled = bool(payload.get("enabled"))
        if not enabled:
            self.semantic_model = None
            return self.pineacam_api_status()
        base_url = str(payload.get("base_url", "")).strip()
        model_name = str(payload.get("model", "")).strip()
        api_key = str(payload.get("api_key", ""))
        if not api_key and self.semantic_model:
            api_key = self.semantic_model.config.api_key
        client = PineaChatCompletions(PineaModelConfig(base_url, model_name, api_key))
        self.semantic_model = client
        return self.pineacam_api_status()

    def pineacam_api_status(self) -> dict[str, Any]:
        config = self.semantic_model.config if self.semantic_model else None
        return {
            "enabled": self.semantic_model is not None,
            "base_url": config.base_url if config else "",
            "model": config.model if config else "",
            "api_key_configured": bool(config and config.api_key),
            "api_key": "",
            "semantic_mode": "model-api" if config else "offline-rules",
            "contract": "Chat Completions -> {action: query|open|close|clarify, box: 1..4|null}",
        }

    def search_memory(self, item: str = "", slot: int | None = None) -> list[dict[str, Any]]:
        with self.lock:
            rows = list(reversed(self.history))
            if item:
                needle = item.casefold()
                rows = [row for row in rows if needle in str(row.get("item", "")).casefold()]
            if slot is not None:
                rows = [row for row in rows if int(row.get("slot", 0)) == slot]
            return rows[:200]

    def update_slot_item(self, payload: dict[str, Any], *, source: str = "手机管理端",
                         expected_revision: int | None = None,
                         agent_event_id: str | None = None,
                         agent_request_fingerprint: str | None = None) -> dict[str, Any]:
        raw_slot = payload.get("box", payload.get("slot"))
        if type(raw_slot) is not int or raw_slot not in self.slots:
            raise ValueError("格号必须是 1-4 的整数")
        slot = raw_slot
        item = payload.get("name", payload.get("item", ""))
        category = payload.get("category", "")
        desc = payload.get("desc", "")
        if not isinstance(item, str) or len(item.strip()) > 120:
            raise ValueError("物品名称必须是 0-120 个字符")
        if not isinstance(category, str) or len(category) > 80:
            raise ValueError("物品类别不能超过 80 个字符")
        if not isinstance(desc, str) or len(desc) > 300:
            raise ValueError("物品说明不能超过 300 个字符")
        item, category, desc = item.strip(), category.strip(), desc.strip()
        with self.lock:
            current = self.slots[slot]
            if expected_revision is not None and int(current.get("item_revision", 0)) != expected_revision:
                raise ValueError(f"revision_conflict:item:{int(current.get('item_revision', 0))}")
            quantity = int(current.get("quantity", 0))
            previous_item = str(current.get("item", ""))
            if quantity > 0 and item != previous_item:
                raise ValueError(f"{slot}号格仍有{quantity}件{previous_item}，请先按存取流程清空后再更换物品名称")
            current["item"] = item
            current["tracked_item"] = item
            current["category"] = category
            current["desc"] = desc
            current["updated_at"] = self._timestamp()
            current["item_revision"] = int(current.get("item_revision", 0)) + 1
            message = f"已更新{slot}号格物品资料。"
            event = {
                "id": uuid.uuid4().hex, "operation": "item_update", "slot": slot,
                "item": item or previous_item, "quantity": quantity,
                "time": current["updated_at"], "result": message, "source": source,
            }
            self.history.append(event)
            self.history = self.history[-2000:]
            self.log("inventory_metadata", message, slot=slot, item=item or previous_item)
            if agent_event_id and agent_request_fingerprint:
                self.agent_request_receipts[agent_event_id] = {
                    "fingerprint": agent_request_fingerprint,
                    "response": {"ok": True, "event_id": agent_event_id,
                                 "revision": current["item_revision"], "message": message},
                    "recorded_at": self._timestamp(),
                }
                self.agent_request_receipts = dict(list(self.agent_request_receipts.items())[-2000:])
            self._persist_state()
            return {"message": message, "event": dict(event), "state": self.state()}

    def set_inventory_reminders(self, payload: dict[str, Any], *, expected_revision: int | None = None,
                                agent_event_id: str | None = None,
                                agent_request_fingerprint: str | None = None) -> dict[str, Any]:
        with self.lock:
            slot = int(payload.get("slot", 0))
            if slot not in self.slots:
                raise ValueError("格号必须是 1-4")
            current = self.slots[slot]
            if expected_revision is not None and int(current.get("reminders_revision", 0)) != expected_revision:
                raise ValueError(f"revision_conflict:reminders:{int(current.get('reminders_revision', 0))}")
            try:
                threshold = int(payload.get("low_stock_threshold", 0))
                days = int(payload.get("expiry_alert_days", 7))
            except (TypeError, ValueError):
                raise ValueError("库存提醒值和临期天数必须是整数")
            if not 0 <= threshold <= 100000 or not 0 <= days <= 365:
                raise ValueError("库存提醒值需为 0-100000，临期提醒天数需为 0-365")
            expiry = str(payload.get("expiry_date", "")).strip()
            if expiry:
                try:
                    date.fromisoformat(expiry)
                except ValueError:
                    raise ValueError("有效期请使用 YYYY-MM-DD 日期")
            current["low_stock_threshold"] = threshold
            if current.get("item"):
                current["tracked_item"] = current["item"]
            current["expiry_alert_days"] = days
            current["expiry_date"] = expiry
            current["reminders_revision"] = int(current.get("reminders_revision", 0)) + 1
            if agent_event_id and agent_request_fingerprint:
                self.agent_request_receipts[agent_event_id] = {
                    "fingerprint": agent_request_fingerprint,
                    "response": {"ok": True, "event_id": agent_event_id,
                                 "revision": current["reminders_revision"]},
                    "recorded_at": self._timestamp(),
                }
                self.agent_request_receipts = dict(list(self.agent_request_receipts.items())[-2000:])
            self._persist_state()
            return {"state": self.state(), "revision": current["reminders_revision"],
                    "message": f"已保存{slot}号格的库存与有效期提醒。"}

    def create_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            try:
                slot = int(payload.get("slot", 0))
                minutes = float(payload.get("duration_minutes", 0))
            except (TypeError, ValueError):
                raise ValueError("请指定有效的格号和等待分钟数")
            name = str(payload.get("name", "")).strip()[:80]
            if slot not in self.slots or not name or not math.isfinite(minutes) or not 0 <= minutes <= 1440:
                raise ValueError("请填写任务名、1-4号格和 0-1440 分钟等待时间")
            inventory = self.slots[slot]
            if not inventory.get("item") or int(inventory.get("quantity", 0)) <= 0:
                raise ValueError(f"{slot}号格还没有登记物品；请先点击“确认存入”")
            if self.doors.get(slot) is not False:
                raise ValueError(f"请先确认{slot}号格门已关闭，再开始任务锁定")
            if self._active_task(slot):
                raise ValueError(f"{slot}号格已有未完成任务")
            now = datetime.now(timezone.utc)
            task = {
                "id": uuid.uuid4().hex,
                "name": name,
                "slot": slot,
                "item": str(inventory.get("item", "")),
                "created_at": now.isoformat(timespec="seconds"),
                "unlock_at": (now + timedelta(minutes=minutes)).isoformat(timespec="seconds"),
                "task_done": False,
                "status": "active",
            }
            self.tasks.append(task)
            self._persist_state()
            self.log("task_start", f"已开始任务锁定：{name}（{slot}号格，{minutes:g}分钟）", slot=slot, task_id=task["id"])
            return {"task": {**task}, "state": self.state(), "message": "任务已开始；等待时间结束并标记任务完成后，才可手动申请开门。"}

    def complete_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            task_id = str(payload.get("task_id", ""))
            task = next((row for row in self.tasks if row.get("id") == task_id), None)
            if not task or self._task_status(task) == "finished":
                raise ValueError("找不到可完成的任务")
            try:
                unlock_at = datetime.fromisoformat(str(task.get("unlock_at", "")))
            except (TypeError, ValueError):
                raise ValueError("任务计时记录无效，暂不能标记任务完成")
            if unlock_at > datetime.now(timezone.utc):
                raise ValueError("任务等待时间尚未结束，暂不能标记任务完成")
            task["task_done"] = True
            task["completed_at"] = self._timestamp()
            status = self._task_status(task)
            self._persist_state()
            self.log("task_complete", f"已标记任务完成：{task.get('name', '')}", slot=task["slot"], task_id=task_id)
            message = "任务完成，已获得开门资格；请再点击“任务完成，申请开门”。" if status == "ready" else "已记录任务完成；等待时间未结束，时间到后即可申请开门。"
            return {"task": {**task, "status": status}, "state": self.state(), "message": message}

    def _open_block_reason(self, slot: int) -> str | None:
        task = self._active_task(slot)
        if not task:
            return None
        status = self._task_status(task)
        if status == "ready":
            return None
        if status == "waiting_time":
            return f"{slot}号格任务已标记完成，但等待时间尚未结束；暂不能开门。"
        return f"{slot}号格正在执行“{task.get('name', '任务')}”；等待时间结束并点击“标记任务完成”后才可开门。"

    def log(self, event: str, message: str, **extra: Any) -> None:
        self.logs.append({"time": time.strftime("%H:%M:%S"), "event": event, "message": message, **extra})
        self.logs = self.logs[-100:]

    @staticmethod
    def get_slots(text: str) -> list[int]:
        slots: list[int] = []
        for match in re.finditer(r"([1-4])\s*号|([一二三四])\s*号", text):
            slot = int(match.group(1)) if match.group(1) else {"一": 1, "二": 2, "三": 3, "四": 4}[match.group(2)]
            if slot not in slots:
                slots.append(slot)
        return slots

    @classmethod
    def get_slot(cls, text: str) -> int | None:
        slots = cls.get_slots(text)
        return slots[0] if slots else None

    def find_item_slot(self, text: str) -> tuple[int | None, str | None]:
        for slot, data in self.slots.items():
            item = str(data.get("item", "")).strip()
            if item and item in text:
                return slot, item
        known = ["钥匙", "水", "药", "文件", "钱包", "眼镜"]
        for item in known:
            if item in text:
                for slot, data in self.slots.items():
                    if data.get("item") == item:
                        return slot, item
                return None, item
        return None, None

    def interpret(self, text: str, *, offline_only: bool = False) -> dict[str, Any]:
        text = text.strip()
        explicit_slots = self.get_slots(text)
        explicit_slot = explicit_slots[0] if explicit_slots else None
        item_slot, item = self.find_item_slot(text)
        slot = explicit_slot or item_slot
        query_words = ("吗", "是否", "开着", "关着", "开没开", "状态", "看看", "查一下", "有没有关", "有没有开")
        open_words = ("打开", "开门", "开启")
        close_words = ("关上", "关好", "关闭", "关门")
        store_words = ("存入", "收在", "放进", "放到", "放入")
        take_words = ("取出", "拿出", "拿走", "给我", "取一下")
        door_request = any(word in text for word in ("门", "柜门", "开着", "关着", "开门", "关门", "打开", "关闭", "柜门状态"))
        action_words = (*open_words, *close_words)
        negative_or_conditional = (
            "不要", "先不要", "别", "先别", "不想", "不希望", "并不想", "不需要",
            "不打算", "不许", "不得", "禁止", "如果", "假如", "假设",
        )
        if door_request and any(word in text for word in action_words):
            if len(explicit_slots) > 1:
                return {"intent": "clarify", "reply": "这句话提到了多个柜门，请只指定一个柜门后再操作；本次没有控制柜门。"}
            if any(marker in text for marker in negative_or_conditional):
                return {"intent": "clarify", "reply": "这句话包含否定或假设条件，请明确说明是否现在执行门动作；本次没有控制柜门。"}
        if self.semantic_model and door_request and not offline_only:
            is_query = any(word in text for word in ("吗", "是否", "开着", "关着", "开了吗", "关了吗", "状态", "看看", "查一下", "有没有关", "有没有开", "开没开")) or text.endswith(("？", "?"))
            mentions_open = any(word in text for word in ("打开", "开门", "开启", "解锁"))
            mentions_close = any(word in text for word in ("关上", "关好", "关闭", "关门"))
            if is_query:
                if explicit_slot and not ((mentions_open or mentions_close) and any(word in text for word in ("要不要", "能不能", "可以吗", "是否打开", "是否关闭"))):
                    return {"intent": "query_door", "slot": explicit_slot, "reply": f"正在查询{explicit_slot}号门，不会执行门动作。", "semantic_source": "local-safety-rule"}
                return {"intent": "clarify", "reply": "这是询问门状态还是要求执行动作？请明确说明，本次没有控制柜门。", "semantic_source": "local-safety-rule"}
            action, model_slot = self.semantic_model.interpret(text)
            explicit_action = (action == "open" and mentions_open and not mentions_close) or (action == "close" and mentions_close and not mentions_open)
            if action == "clarify" or model_slot is None or not explicit_slot or model_slot != explicit_slot or not explicit_action:
                return {"intent": "clarify", "reply": "请明确说出格号和开门/关门动作；本次没有控制柜门。", "semantic_source": "pinea-model-api"}
            mapped = {"open": "open_door", "close": "close_door"}[action]
            return {"intent": mapped, "slot": explicit_slot,
                    "reply": f"松果模型识别为{explicit_slot}号门的{action}操作。",
                    "requires_confirmation": False, "semantic_source": "pinea-model-api"}
        if not slot and any(word in text for word in ("门", "柜门")):
            return {"intent": "clarify", "reply": "请告诉我要操作几号门，例如“3号门开着吗”。"}
        is_query = any(word in text for word in query_words) or text.endswith(("？", "?"))
        mentions_open = any(word in text for word in open_words)
        mentions_close = any(word in text for word in close_words)
        if mentions_open and mentions_close:
            return {"intent": "clarify", "reply": "这句话同时提到开门和关门，请明确只执行一个动作。"}
        if (mentions_open or mentions_close) and is_query:
            return {"intent": "clarify", "reply": "这是询问是否执行还是要求执行？请明确说“打开3号门”或“3号门现在开着吗”。"}
        if explicit_slot and mentions_open:
            return {"intent": "open_door", "slot": explicit_slot, "reply": f"准备打开{explicit_slot}号门。", "requires_confirmation": False}
        if explicit_slot and mentions_close:
            return {"intent": "close_door", "slot": explicit_slot, "reply": f"准备关闭{explicit_slot}号门。", "requires_confirmation": False}
        if explicit_slot and ("门" in text) and is_query:
            return {"intent": "query_door", "slot": explicit_slot, "reply": f"正在查询{explicit_slot}号门，不会让门动作。"}
        if any(word in text for word in store_words):
            item_name = item or self.extract_item(text)
            if not slot or not item_name:
                return {"intent": "clarify", "reply": "请明确要存入的物品名称和格号；本次没有改变库存。"}
            return {"intent": "store_item", "slot": slot, "item": item_name, "reply": "识别为存入，请确认物品、格子和数量后提交。"}
        if any(word in text for word in take_words):
            item_name = item or self.extract_item(text)
            if not slot or not item_name:
                return {"intent": "clarify", "reply": "请明确要取出的物品名称和格号；本次没有改变库存。"}
            return {"intent": "take_item", "slot": slot, "item": item_name, "reply": "识别为取出，请确认物品、格子和数量后更新库存。"}
        if item or any(word in text for word in ("在哪", "哪里", "位置")):
            if item_slot:
                return {"intent": "query_item", "slot": item_slot, "item": item, "reply": f"{item}在{item_slot}号格。"}
            return {"intent": "query_item", "item": item, "reply": f"暂时没有找到{item or '这个物品'}的库存记录。"}
        return {"intent": "unknown", "reply": "我还没听懂。请说“3号门开着吗”或“把3号门打开”。"}

    @staticmethod
    def extract_item(text: str) -> str:
        for item in ("钥匙", "水", "药", "文件", "钱包", "眼镜"):
            if item in text:
                return item
        return ""

    @staticmethod
    def _normalize_habit_item(value: Any) -> str:
        return re.sub(r"[\s，,。.!！?？、：:·_\-]", "", str(value).casefold())

    def resolve_habit_items(self, requested_items: list[str]) -> list[dict[str, Any]]:
        """Resolve each scene item against remembered locations without changing inventory."""
        resolved: list[dict[str, Any]] = []
        with self.lock:
            catalog = []
            for slot, slot_data in self.slots.items():
                name = str(slot_data.get("tracked_item") or slot_data.get("item") or "").strip()
                normalized = self._normalize_habit_item(name)
                if not normalized:
                    continue
                catalog.append({
                    "slot": slot,
                    "item": name,
                    "normalized": normalized,
                    "quantity": max(0, int(slot_data.get("quantity", 0))),
                })
            for requested_item in requested_items:
                target = self._normalize_habit_item(requested_item)
                exact = [entry for entry in catalog if target and entry["normalized"] == target]
                candidates = exact or [entry for entry in catalog if target and (
                    target in entry["normalized"] or entry["normalized"] in target
                )]
                if not candidates:
                    resolved.append({"requested_item": requested_item, "status": "unregistered_location",
                                     "available": False, "slot": None, "candidates": []})
                    continue
                candidate_slots = sorted({entry["slot"] for entry in candidates})
                # Substring similarity is only a hint, never enough to decide an
                # item identity (for example, “钥匙” vs. “车钥匙”).
                if not exact or len(candidate_slots) > 1:
                    resolved.append({"requested_item": requested_item, "status": "ambiguous_location",
                                     "available": False, "slot": None, "candidates": candidate_slots,
                                     "candidate_items": [entry["item"] for entry in candidates],
                                     "message": "物品名称不完全一致或多个柜格都匹配，需要先明确物品和位置。"})
                    continue
                entry = candidates[0]
                available = entry["quantity"] > 0
                resolved.append({
                    "requested_item": requested_item,
                    "status": "found" if available else "missing",
                    "available": available,
                    "item": entry["item"],
                    "slot": entry["slot"],
                    "quantity": entry["quantity"],
                    "candidates": [entry["slot"]],
                })
        return resolved

    def _habit_inventory_snapshot(self) -> dict[str, dict[str, Any]]:
        return {
            str(slot): {
                "item": str(data.get("item", "")),
                "tracked_item": str(data.get("tracked_item", "")),
                "quantity": max(0, int(data.get("quantity", 0))),
                "item_revision": int(data.get("item_revision", 0)),
            }
            for slot, data in self.slots.items()
        }

    def _create_habit_open_plan(self, routine: dict[str, Any], suggestions: list[dict[str, Any]],
                                habit_revision: int) -> str | None:
        target_slots = sorted({int(row["slot"]) for row in suggestions
                               if row.get("status") == "found" and row.get("slot") in self.slots})
        if not target_slots:
            return None
        now = time.time()
        self.habit_open_plans = {
            key: value for key, value in self.habit_open_plans.items()
            if now - float(value.get("created_at", 0)) <= 300 and not value.get("consumed")
        }
        plan_id = uuid.uuid4().hex
        self.habit_open_plans[plan_id] = {
            "routine_id": routine["id"], "routine": json.loads(json.dumps(routine, ensure_ascii=False)),
            "habit_revision": habit_revision,
            "inventory_snapshot": self._habit_inventory_snapshot(),
            "suggestions": json.loads(json.dumps(suggestions, ensure_ascii=False)),
            "target_slots": target_slots, "created_at": now, "consumed": False,
        }
        return plan_id

    def open_habit_scene(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Open only uniquely resolved scene slots after an explicit user confirmation."""
        if payload.get("confirmed_by_user") is not True:
            raise ValueError("必须由用户点击“确认打开清单对应柜门”后才能执行")
        event_id = payload.get("event_id")
        plan_id = payload.get("plan_id")
        if not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", event_id):
            raise ValueError("event_id 必须为 1-128 位字母、数字或 . _ : -")
        if not isinstance(plan_id, str) or not re.fullmatch(r"[a-f0-9]{32}", plan_id):
            raise ValueError("plan_id 无效；请重新说一次场景，刷新清单")
        fingerprint = hashlib.sha256(json.dumps({
            "operation": "habit_scene_open", "plan_id": plan_id,
            "confirmed_by_user": True,
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

        with self.lock, habit_memory.lock:
            receipt = self.agent_request_receipts.get(event_id)
            if receipt:
                if not hmac.compare_digest(str(receipt.get("fingerprint", "")), fingerprint):
                    raise ValueError("event_id 已用于不同内容")
                response = dict(receipt.get("response", {}))
                response["duplicate"] = True
                response["state"] = self.state()
                if not response.get("completed", False):
                    response["recovery_required"] = True
                    response["message"] = "上次开门结果未完整保存；为避免重复动作，请先查询相关柜门状态。"
                return response

            plan = self.habit_open_plans.get(plan_id)
            if not plan or time.time() - float(plan.get("created_at", 0)) > 300:
                self.habit_open_plans.pop(plan_id, None)
                raise ValueError("确认已过期；请重新说一次场景，刷新清单后再确认")
            if plan.get("consumed"):
                raise ValueError("此清单确认已使用；请重新说一次场景后再操作")
            snapshot = habit_memory.get()
            if snapshot["revision"] != int(plan.get("habit_revision", -1)):
                raise ValueError("场景清单已被修改；请重新识别场景后再确认")
            if self._habit_inventory_snapshot() != plan.get("inventory_snapshot"):
                raise ValueError("物品库存或位置已变化；请重新识别场景，避免按旧清单开门")
            routine = plan["routine"]
            suggestions = plan["suggestions"]
            target_slots = list(plan["target_slots"])
            if not target_slots:
                raise ValueError("清单没有唯一匹配且库存充足的物品；没有执行开门")

            response: dict[str, Any] = {
                "ok": True, "event_id": event_id, "routine": routine,
                "suggestions": suggestions, "doors": [], "completed": False,
                "hardware_mode": "serial" if isinstance(self.hardware, SerialHardwareAdapter) else "sim",
                "message": "正在按用户确认逐格处理清单中的柜门。",
            }
            plan["consumed"] = True
            self.agent_request_receipts[event_id] = {
                "fingerprint": fingerprint, "response": dict(response),
                "recorded_at": self._timestamp(), "operation": "habit_scene_open",
            }
            self.agent_request_receipts = dict(list(self.agent_request_receipts.items())[-2000:])
            self._persist_state()

            for slot in target_slots:
                door_result: dict[str, Any] = {"slot": slot, "open": None, "status": "unknown",
                                               "message": "门状态未知"}
                blocked = self._open_block_reason(slot)
                if isinstance(self.hardware, SerialHardwareAdapter) and not self.hardware.supports_status:
                    if blocked:
                        door_result.update({"status": "blocked", "message": blocked})
                    else:
                        try:
                            opened = self.command(f"打开{slot}号门", offline_only=True, match_habits=False)
                            hardware = opened.get("hardware", {})
                            if hardware.get("command_accepted"):
                                door_result.update({
                                    "open": None,
                                    "status": "command_accepted",
                                    "message": opened.get("reply", f"已发送{slot}号门开门指令，但实际状态未知。"),
                                    "hardware": hardware,
                                })
                            else:
                                door_result.update({
                                    "open": None,
                                    "status": "unknown",
                                    "message": opened.get("reply", f"{slot}号门状态未知。"),
                                    "hardware": hardware,
                                })
                        except Exception as exc:
                            self.doors[slot] = None
                            door_result.update({"open": None, "status": "unknown",
                                                "message": f"{slot}号门控制失败，实际状态未知：{exc}"})
                    response["doors"].append(door_result)
                    self.agent_request_receipts[event_id]["response"] = dict(response)
                    self.agent_request_receipts[event_id]["recorded_at"] = self._timestamp()
                    self._persist_state()
                    continue
                try:
                    queried = self.hardware.query_door(slot)
                    actual = queried.get("open")
                    if type(actual) is not bool:
                        raise RuntimeError("没有收到有效门磁状态，门状态未知")
                    self._observe_door(slot, actual)
                    if blocked:
                        door_result.update({"open": actual, "status": "blocked",
                                            "message": blocked, "hardware": queried})
                    elif actual:
                        door_result.update({"open": True, "status": "already_open",
                                            "message": f"{slot}号门已经打开，无需重复发送开门指令。",
                                            "hardware": queried})
                    else:
                        opened = self.command(f"打开{slot}号门", offline_only=True, match_habits=False)
                        hardware = opened.get("hardware", {})
                        door_open = hardware.get("open")
                        if type(door_open) is not bool:
                            raise RuntimeError("没有收到有效门磁状态，门状态未知")
                        confirmed = hardware.get("confirmed", True) is True and door_open is True
                        door_result.update({
                            "open": door_open,
                            "status": "opened" if confirmed else "mismatch",
                            "message": opened.get("reply", f"{slot}号门状态{'已确认打开' if confirmed else '未能确认'}。"),
                            "hardware": hardware,
                        })
                except Exception as exc:
                    self.doors[slot] = None
                    door_result.update({"open": None, "status": "unknown",
                                        "message": f"{slot}号门操作或门磁查询失败，实际状态未知：{exc}"})
                    self._persist_state()
                response["doors"].append(door_result)
                self.agent_request_receipts[event_id]["response"] = dict(response)
                self.agent_request_receipts[event_id]["recorded_at"] = self._timestamp()
                self._persist_state()

            response["completed"] = True
            opened_slots = [str(row["slot"]) for row in response["doors"]
                            if row["status"] in {"opened", "already_open"}]
            accepted_slots = [str(row["slot"]) for row in response["doors"]
                              if row["status"] == "command_accepted"]
            other_count = len(response["doors"]) - len(opened_slots) - len(accepted_slots)
            summary = f"已处理{len(response['doors'])}个柜格；门磁确认打开：{'、'.join(opened_slots) + '号' if opened_slots else '无'}。"
            if accepted_slots:
                summary += f"已收到固件应答但没有门磁确认：{'、'.join(accepted_slots)}号。"
            if other_count:
                summary += f"另有{other_count}个柜格受阻、状态不符或未知，请查看逐格结果。"
            response["message"] = summary + "开门不会减少库存；请在物品实际取出后再点击“确认取出”。"
            response["state"] = self.state()
            self.agent_request_receipts[event_id]["response"] = dict(response)
            self.agent_request_receipts[event_id]["recorded_at"] = self._timestamp()
            self._persist_state()
            return response

    def match_habit_scene(self, text: str) -> dict[str, Any] | None:
        routine = habit_memory.match(text)
        if not routine:
            return None
        with self.lock:
            habit_snapshot = habit_memory.get()
            current_routine = next((row for row in habit_snapshot["habits"].get("routines", [])
                                    if row.get("id") == routine.get("id")), None)
            if current_routine is None:
                return {"intent": "clarify", "reply": "这个场景刚被删除，请重新说清要带哪些物品。",
                        "text": text, "state": self.state(), "door_actions_allowed": False}
            routine = current_routine
            suggestions = self.resolve_habit_items(routine.get("items", []))
            plan_id = self._create_habit_open_plan(routine, suggestions, habit_snapshot["revision"])
            found = [entry for entry in suggestions if entry.get("status") == "found"]
            missing = [entry for entry in suggestions if entry.get("status") == "missing"]
            unregistered = [entry for entry in suggestions if entry.get("status") == "unregistered_location"]
            ambiguous = [entry for entry in suggestions if entry.get("status") == "ambiguous_location"]
            summary = "；".join(
                f"{entry['requested_item']}在{entry['slot']}号格（库存{entry['quantity']}）" if entry.get("status") == "found"
                else f"{entry['requested_item']}缺失（记忆位置{entry['slot']}号格）" if entry.get("status") == "missing"
                else f"{entry['requested_item']}位置不明确（候选{entry.get('candidates', [])}）" if entry.get("status") == "ambiguous_location"
                else f"{entry['requested_item']}未登记位置" for entry in suggestions
            )
            reply = f"记得你常用的{routine['name']}清单：{summary}。确认后我才会打开唯一匹配且有库存的柜格。"
            self.log("habit_match", reply, routine_id=routine.get("id"))
            return {"intent": "habit_reminder", "routine": routine, "suggestions": suggestions,
                    "habit_revision": habit_snapshot["revision"], "plan_id": plan_id,
                    "door_actions_allowed": False, "reply": reply, "text": text, "state": self.state(),
                    "summary": {"found": len(found), "missing": len(missing),
                                "unregistered_location": len(unregistered), "ambiguous": len(ambiguous)}}

    def command(self, text: str, *, offline_only: bool = False,
                match_habits: bool = True) -> dict[str, Any]:
        habit_result = self.match_habit_scene(text) if match_habits else None
        if habit_result:
            return habit_result
        with self.lock:
            result = self.interpret(text, offline_only=offline_only)
            intent = result["intent"]
            if intent == "query_door":
                slot = result["slot"]
                try:
                    hardware = self.hardware.query_door(slot)
                except Exception as exc:
                    self.doors[slot] = None
                    self._observe_door(slot, None)
                    result["reply"] = f"{slot}号门状态未知，本次只查询，没有执行开门或关门：{exc}"
                    result["hardware"] = self.hardware.diagnostics()
                    self._persist_state()
                else:
                    result["hardware"] = hardware
                    if type(hardware.get("open")) is bool:
                        self._observe_door(slot, hardware["open"])
                        result["reply"] = f"{slot}号门目前{'开着' if hardware['open'] else '关着'}，本次只查询，门没有动作。"
                    else:
                        self._observe_door(slot, None)
                        result["reply"] = f"{slot}号门状态未知，本次只查询，没有执行开门或关门。"
                    self._persist_state()
            elif intent == "open_door":
                slot = result["slot"]
                blocked = self._open_block_reason(slot)
                if blocked:
                    self.log("open_blocked", blocked, slot=slot)
                    result = {"intent": "blocked", "slot": slot, "reply": blocked}
                else:
                    previous_state = self.doors[slot]
                    self.door_expected[slot] = True
                    try:
                        hardware = self.hardware.open_door(slot)
                    except Exception as exc:
                        self.doors[slot] = None
                        self._observe_door(slot, None)
                        result["reply"] = f"打开{slot}号门失败，门状态未知：{exc}"
                        result["hardware"] = self.hardware.diagnostics()
                        self.log("open_door_error", result["reply"], slot=slot)
                        self._persist_state()
                    else:
                        door_open = hardware.get("open")
                        if type(door_open) is bool:
                            baseline = hardware.get("previous_open", previous_state)
                            changed = baseline is False and door_open is True
                            self._observe_door(slot, door_open)
                            if changed:
                                self.action_count += 1
                            if hardware.get("confirmed", True):
                                result["reply"] = f"已确认打开{slot}号门；开门不代表物品已取走。"
                            else:
                                result["reply"] = f"开门指令已发送，但门磁反馈为{'开' if door_open else '关'}，与目标不符，请检查。"
                        elif hardware.get("command_accepted"):
                            self._observe_door(slot, None)
                            self.action_count += 1
                            result["reply"] = f"已发送打开{slot}号门并收到固件 AA 应答；当前没有门磁 STATUS，实际门状态未知。开门不代表物品已取走。"
                        else:
                            self._observe_door(slot, None)
                            result["reply"] = f"打开{slot}号门后未能确认实际门状态，请检查。"
                        result["hardware"] = hardware
                        self.log("open_door", result["reply"], slot=slot)
                        self._persist_state()
            elif intent == "close_door":
                slot = result["slot"]
                previous_state = self.doors[slot]
                self.door_expected[slot] = False
                try:
                    hardware = self.hardware.close_door(slot)
                except Exception as exc:
                    self.doors[slot] = None
                    self._observe_door(slot, None)
                    result["reply"] = f"关闭{slot}号门失败，门状态未知：{exc}"
                    result["hardware"] = self.hardware.diagnostics()
                    self.log("close_door_error", result["reply"], slot=slot)
                    self._persist_state()
                else:
                    door_open = hardware.get("open")
                    if type(door_open) is bool:
                        baseline = hardware.get("previous_open", previous_state)
                        changed = baseline is True and door_open is False
                        self._observe_door(slot, door_open)
                        if changed:
                            self.action_count += 1
                        if hardware.get("confirmed", True):
                            result["reply"] = f"已确认关闭{slot}号门（门磁已反馈）。"
                        else:
                            result["reply"] = f"关门指令已发送，但门磁反馈为{'开' if door_open else '关'}，与目标不符，请检查。"
                    elif hardware.get("command_accepted"):
                        self._observe_door(slot, None)
                        self.action_count += 1
                        result["reply"] = f"已发送关闭{slot}号门并收到固件 AA 应答；当前没有门磁 STATUS，实际门状态未知。"
                    else:
                        self._observe_door(slot, None)
                        result["reply"] = f"关闭{slot}号门后未能确认实际门状态，请检查。"
                    result["hardware"] = hardware
                    self.log("close_door", result["reply"], slot=slot)
                    self._persist_state()
            else:
                self.log("command", text, intent=intent)
            result["text"] = text
            result["state"] = self.state()
            return result

    def estimate_calories(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("food", "")).strip()
        if not name or len(name) > 80:
            raise ValueError("请输入 1 到 80 个字符的食品名称")
        try:
            grams = float(payload.get("grams", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError("食用重量必须是数字") from exc
        if not math.isfinite(grams) or not 0 < grams <= 50000:
            raise ValueError("食用重量需大于 0 且不超过 50000 克")
        supplied = payload.get("kcal_per_100g")
        source = str(payload.get("source", "")).strip()[:200]
        with self.lock:
            if supplied not in (None, ""):
                try:
                    kcal_per_100g = float(supplied)
                except (TypeError, ValueError) as exc:
                    raise ValueError("每 100 克热量必须是数字") from exc
                if not math.isfinite(kcal_per_100g) or not 0 <= kcal_per_100g <= 1500:
                    raise ValueError("每 100 克热量需在 0 到 1500 千卡之间")
                self.nutrition[name] = {
                    "kcal_per_100g": kcal_per_100g,
                    "source": source,
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                self._persist_state()
            elif name not in self.nutrition:
                raise ValueError("这项食品还没有热量参数，请填写每 100 克热量后估算")
            record = self.nutrition[name]
            estimate = round(record["kcal_per_100g"] * grams / 100, 1)
            return {
                "food": name,
                "grams": grams,
                "kcal_per_100g": record["kcal_per_100g"],
                "estimated_kcal": estimate,
                "source": record["source"],
                "updated_at": record["updated_at"],
                "notice": "估算值取决于所填参数及实际份量，请以食品包装标示为准。",
            }

    def lookup_food_barcode(self, payload: dict[str, Any]) -> dict[str, Any]:
        code = re.sub(r"\s+", "", str(payload.get("code", "")))
        if not re.fullmatch(r"\d{8,14}", code):
            raise ValueError("请输入有效的 8 到 14 位食品条码")
        url = f"https://world.openfoodfacts.org/api/v3/product/{code}.json?fields=code,product_name,brands,categories,quantity,product_quantity,product_quantity_unit,nutriments"
        request = Request(url, headers={"User-Agent": "HackFlowsSmartLocker/0.1 (local prototype)"})
        try:
            with urlopen(request, timeout=8) as response:
                result = json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            raise RuntimeError("食品数据库暂时无法访问，请检查网络或手动输入包装热量") from exc
        if result.get("status") != 1 or not isinstance(result.get("product"), dict):
            raise ValueError("数据库暂未收录此条码，请根据包装标签手动录入")
        product = result["product"]
        name = str(product.get("product_name", "")).strip()
        if not name:
            name = f"食品 {code}"
        nutriments = product.get("nutriments") or {}
        kcal = nutriments.get("energy-kcal_100g") or nutriments.get("energy-kcal_value")
        if kcal is None and nutriments.get("energy_100g") is not None:
            try:
                kcal = float(nutriments["energy_100g"]) / 4.184
            except (TypeError, ValueError):
                kcal = None
        try:
            kcal_value = float(kcal) if kcal is not None else None
        except (TypeError, ValueError):
            kcal_value = None
        if kcal_value is not None and (not math.isfinite(kcal_value) or not 0 <= kcal_value <= 1500):
            kcal_value = None
        quantity = str(product.get("quantity", "")).strip()
        if not quantity and product.get("product_quantity") is not None:
            quantity = f"{product['product_quantity']} {product.get('product_quantity_unit', '')}".strip()
        suggested_grams = None
        weight_match = re.search(r"(\d+(?:[.,]\d+)?)\s*(kg|克|g)(?![a-z])", quantity, re.IGNORECASE)
        if weight_match:
            amount = float(weight_match.group(1).replace(",", "."))
            suggested_grams = amount * 1000 if weight_match.group(2).lower() == "kg" else amount
        categories = product.get("categories", "")
        if isinstance(categories, list):
            categories = ", ".join(str(value) for value in categories[:4])
        record_source = f"Open Food Facts 条码 {code}"
        with self.lock:
            if kcal_value is not None:
                self.nutrition[name] = {
                    "kcal_per_100g": round(kcal_value, 1),
                    "source": record_source,
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                self._persist_state()
        return {
            "code": code,
            "food": name,
            "brand": str(product.get("brands", ""))[:200],
            "category": str(categories)[:300],
            "package_quantity": quantity,
            "suggested_grams": suggested_grams,
            "kcal_per_100g": round(kcal_value, 1) if kcal_value is not None else None,
            "source": record_source,
            "notice": "条码资料来自社区食品数据库；请对照包装标签核实。",
        }

    def confirm_inventory(self, payload: dict[str, Any], *, source: str | None = None,
                           occurred_at: str | None = None,
                           photo_event: str = "user_confirmed_take",
                           user_confirmed: bool = False,
                           agent_event_id: str | None = None,
                           agent_request_fingerprint: str | None = None) -> dict[str, Any]:
        with self.lock:
            operation = payload.get("operation")
            try:
                slot = int(payload.get("slot", 0))
                quantity = int(payload.get("quantity", 1))
            except (TypeError, ValueError):
                raise ValueError("格号和数量必须是整数")
            item = str(payload.get("item", "")).strip()
            if slot not in self.slots or not item or operation not in {"store", "take"} or quantity < 1:
                raise ValueError("请提供正确的存取操作、物品和 1-4 号格，数量至少为 1")
            current = self.slots[slot]
            active_task = self._active_task(slot)
            if operation == "take" and source is not None and not user_confirmed:
                raise ValueError("Agent 的取出报告不能代替用户确认或已验证的取物传感器；库存未变更")
            if operation == "take" and active_task:
                if self._task_status(active_task) != "ready":
                    raise ValueError(f"{slot}号格的任务尚未完成解锁步骤，当前不能确认取出")
                if self.doors.get(slot) is not True:
                    raise ValueError(f"{slot}号格门尚未确认打开，不能确认取出")
            if operation == "store":
                if current["item"] and current["item"] != item:
                    raise ValueError(f"{slot}号格已有{current['item']}，不能直接混放")
                expiry = str(payload.get("expiry_date", "")).strip()
                if expiry:
                    try:
                        date.fromisoformat(expiry)
                    except ValueError:
                        raise ValueError("有效期请使用 YYYY-MM-DD 日期")
                if current["quantity"] > 0 and expiry and current.get("expiry_date") and expiry != current["expiry_date"]:
                    raise ValueError("同一格已有不同有效期的同名物品；请先处理现有库存，避免覆盖日期")
                current["item"] = item
                current["tracked_item"] = item
                current["quantity"] += quantity
                current["category"] = str(payload.get("category", current.get("category", "")))[:80]
                current["desc"] = str(payload.get("desc", current.get("desc", "")))[:300]
                if expiry:
                    current["expiry_date"] = expiry
                current["updated_at"] = occurred_at or self._timestamp()
                message = (f"Agent报告放入{quantity}件{item}到{slot}号格。" if source else
                           f"已确认存入{quantity}件{item}到{slot}号格。")
            else:
                if current["item"] != item or current["quantity"] < quantity:
                    raise ValueError(f"{slot}号格没有足够的{item}；库存未变更")
                current["quantity"] -= quantity
                if current["quantity"] == 0:
                    current["item"] = ""
                    current["category"] = ""
                    current["desc"] = ""
                    current["expiry_date"] = ""
                current["updated_at"] = occurred_at or self._timestamp()
                message = f"已确认取出{quantity}件{item}，库存已更新。"
            current["item_revision"] = int(current.get("item_revision", 0)) + 1
            operation_id = uuid.uuid4().hex
            task = self._active_task(slot) if operation == "take" else None
            event = {
                "id": operation_id,
                "operation": operation,
                "slot": slot,
                "item": item,
                "quantity": quantity,
                "time": occurred_at or self._timestamp(),
                "result": message,
                "source": source or ("模拟模式·用户确认" if not isinstance(self.hardware, SerialHardwareAdapter)
                                      else "串口模式·用户确认"),
                "task_id": task["id"] if task else None,
            }
            if agent_event_id:
                event["agent_event_id"] = agent_event_id
            self.history.append(event)
            self.history = self.history[-2000:]
            face_record = None
            if operation == "take":
                if task:
                    task["status"] = "finished"
                    task["finished_at"] = self._timestamp()
                # There is no verified removal sensor. A take event reaches this point
                # only through an explicit confirmation; it may schedule the local camera.
                try:
                    face_record = face_memory.schedule(
                        slot, item, operation_id, event=photo_event,
                        source=event["source"], taken_at=event["time"], quantity=quantity,
                    )
                    event["photo_record_id"] = face_record["id"]
                except Exception as exc:
                    self.log("photo_capture", f"取物已确认，但本机照片记录失败：{exc}", slot=slot,
                             operation_id=operation_id)
            self.log("inventory", message, slot=slot, item=item, operation=operation,
                     operation_id=operation_id)
            if agent_event_id and agent_request_fingerprint:
                receipt_response = {
                    "ok": True,
                    "event_id": agent_event_id,
                    "operation_id": operation_id,
                }
                if face_record:
                    receipt_response["photo_record_id"] = face_record.get("id")
                    receipt_response["photo_status"] = face_record.get("status")
                self.agent_request_receipts[agent_event_id] = {
                    "fingerprint": agent_request_fingerprint,
                    "response": receipt_response,
                    "recorded_at": self._timestamp(),
                }
            self._persist_state()
            return {"reply": message, "state": self.state(), "inventory": self.pineacam_inventory(),
                    "event": dict(event), "face_record": face_record}



habit_memory = HabitMemory(HABIT_MEMORY_FILE)
app = LockerApp()
face_memory = FaceMemory(DATA_DIR, vision)
app.start_door_monitor()
microphone = Microphone()


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, payload: Any, content_type: str = "application/json; charset=utf-8") -> None:
        raw = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/state":
            self._send(200, app.state())
            return
        if path == "/api/habits":
            self._send(200, habit_memory.get())
            return
        if path == "/api/pineacam/status":
            self._send(200, app.pineacam_status())
            return
        if path == "/api/inventory":
            self._send(200, app.pineacam_inventory())
            return
        if path == "/api/pineacam/config":
            self._send(200, app.pineacam_api_status())
            return
        if path == "/api/face-records":
            self._send(200, {"records": face_memory.list_records(), "config": face_memory.status()})
            return
        if path == "/api/memory":
            query = parse_qs(urlparse(self.path).query)
            item = str((query.get("item") or [""])[0]).strip()
            raw_slot = str((query.get("slot") or [""])[0]).strip()
            try:
                slot = int(raw_slot) if raw_slot else None
            except ValueError:
                self._send(400, {"error": "格号筛选必须是 1-4"})
                return
            if slot is not None and slot not in app.slots:
                self._send(400, {"error": "格号筛选必须是 1-4"})
                return
            self._send(200, {"records": app.search_memory(item, slot)})
            return
        if path == "/api/face-recording/config":
            self._send(200, face_memory.status())
            return
        face_image = re.fullmatch(r"/api/face-records/([a-f0-9]{32})/image/(\d+)", path)
        if face_image:
            image = face_memory.image(face_image.group(1), int(face_image.group(2)))
            if image is not None:
                self._send(200, image, "image/jpeg")
            else:
                self._send(404, {"error": "抓拍照片不存在或已过期"})
            return
        if path == "/api/nutrition":
            self._send(200, {"foods": app.state()["nutrition"]})
            return
        if path in {"/", "/index.html"}:
            self._serve(FRONTEND / "index.html", "text/html; charset=utf-8")
            return
        if path.startswith("/") and not path.startswith(("/api/", "/agent/")):
            target = (FRONTEND / path.lstrip("/")).resolve()
            try:
                target.relative_to(FRONTEND.resolve())
            except ValueError:
                target = None
            if target is not None and target.is_file():
                content_types = {
                    ".css": "text/css; charset=utf-8",
                    ".js": "application/javascript; charset=utf-8",
                    ".webmanifest": "application/manifest+json; charset=utf-8",
                    ".json": "application/json; charset=utf-8",
                    ".svg": "image/svg+xml",
                    ".webp": "image/webp",
                    ".png": "image/png",
                    ".jpg": "image/jpeg",
                }
                content_type = content_types.get(target.suffix.lower(), "application/octet-stream")
                self._serve(target, content_type)
                return
        self._send(404, {"error": "没有找到这个地址"})

    def _serve(self, target: Path, content_type: str) -> None:
        try:
            self._send(200, target.read_bytes(), content_type)
        except FileNotFoundError:
            self._send(404, {"error": "页面文件不存在"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 2 * 1024 * 1024:
                self._send(413, {"error": "请求体大小超过 2 MiB"})
                return
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("请求内容必须是 JSON 对象")
            if path == "/api/assistant/chat":
                question = payload.get("message")
                if not isinstance(question, str) or not question.strip() or len(question) > 1000:
                    raise ValueError("message 必须是 1-1000 个字符")
                model = app.semantic_model
                if model is None:
                    self._send(409, {"error": "请先在“管理”中配置并启用松果 AI API。"})
                    return
                snapshot = app.state()
                current_data = {
                    "hardware_mode": snapshot.get("hardware_mode"),
                    "door_status": snapshot.get("doors", {}),
                    "inventory": app.pineacam_inventory(),
                    "habits": habit_memory.get(),
                    "recent_records": app.search_memory()[:20],
                    "data_source": "本地储物柜后端当前数据；习惯来自同一份 habit_memory.json",
                }
                try:
                    reply = model.chat(question.strip(), current_data)
                except ValueError as exc:
                    self._send(502, {"error": str(exc)})
                    return
                self._send(200, {"reply": reply})
                return
            if path == "/api/pineacam/config":
                self._send(200, app.configure_pineacam_api(payload))
                return
            if path == "/api/habits/match":
                text = payload.get("text")
                if not isinstance(text, str) or not text.strip() or len(text) > 1000:
                    raise ValueError("text 必须是 1-1000 个字符")
                matched = app.match_habit_scene(text.strip())
                if matched:
                    self._send(200, matched)
                else:
                    self._send(200, {"intent": "no_scene", "door_actions_allowed": False,
                                     "reply": "没有匹配到出行场景；未执行柜门动作。"})
                return
            if path == "/api/habits/open":
                self._send(200, app.open_habit_scene(payload))
                return
            if path == "/api/habits":
                expected_revision = payload.get("expected_revision")
                if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0):
                    raise ValueError("expected_revision 必须是非负整数")
                event_id = payload.get("event_id")
                if event_id is not None and (not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", event_id)):
                    raise ValueError("event_id 必须为 1-128 位字母、数字或 . _ : -")
                try:
                    result = habit_memory.replace(payload.get("habits", {}),
                                                  expected_revision=expected_revision, event_id=event_id)
                except HabitConflictError as exc:
                    self._send(409, {"ok": False, "error": "revision_conflict", "message": str(exc),
                                     "current_revision": exc.current_revision, "current": exc.current})
                    return
                self._send(200, {"ok": True, **result})
                return
            if path == "/api/face-recording/config":
                self._send(200, face_memory.configure(payload.get("enabled", False)))
                return
            if path == "/api/face-records/delete":
                record_id = str(payload.get("record_id", ""))
                if not re.fullmatch(r"[a-f0-9]{32}", record_id):
                    raise ValueError("抓拍记录编号无效")
                if not face_memory.delete(record_id):
                    self._send(404, {"error": "记录不存在或已过期"})
                    return
                self._send(200, {"deleted": True, "records": face_memory.list_records()})
                return
            if path in {"/api/command", "/api/voice/command"}:
                text = str(payload.get("text", "")).strip()
                if not text:
                    raise ValueError("请输入一句话")
                self._send(200, app.command(text, offline_only=path == "/api/voice/command"))
                return
            if path == "/api/audio/start":
                microphone.start()
                self._send(200, {"recording": True, "message": "已开始录音，请说完后再次点击结束录音"})
                return
            if path == "/api/audio/stop":
                with tempfile.TemporaryDirectory(prefix="smart-locker-mic-") as folder:
                    wav_path = Path(folder) / "recording.wav"
                    microphone.stop(wav_path)
                    text = transcribe_wav_bytes(wav_path.read_bytes())
                self._send(200, {"recording": False, "text": text, "message": "听写完成"})
                return
            if path == "/api/vision/identify":
                result = vision.identify()
                self._send(200, {"vision": result, "message": f"已识别：{result['item']}"})
                return
            if path == "/api/inventory/confirm":
                self._send(200, app.confirm_inventory(payload))
                return
            if path == "/api/inventory/reminders":
                self._send(200, app.set_inventory_reminders(payload))
                return
            if path == "/api/tasks":
                self._send(200, app.create_task(payload))
                return
            if path == "/api/tasks/complete":
                self._send(200, app.complete_task(payload))
                return
            if path == "/api/nutrition/estimate":
                self._send(200, app.estimate_calories(payload))
                return
            if path == "/api/nutrition/barcode":
                self._send(200, app.lookup_food_barcode(payload))
                return
            self._send(404, {"error": "没有找到这个地址"})
        except (ValueError, TimeoutError, RuntimeError) as exc:
            response = {"error": str(exc)}
            if path == "/api/command":
                response["state"] = app.state()
            self._send(502 if isinstance(exc, (TimeoutError, RuntimeError)) else 400, response)
        except Exception as exc:
            response = {"error": str(exc)}
            if path == "/api/command":
                response["state"] = app.state()
            self._send(500, response)

    def log_message(self, fmt: str, *args: Any) -> None:
        return



class AgentInventoryHandler(BaseHTTPRequestHandler):
    """Authenticated LAN bridge for the external Agent inventory contract."""

    def _send(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_image(self, status: int, image: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(image)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(image)

    def _authorized(self) -> bool:
        if not AGENT_API_TOKEN:
            self._send(503, {"ok": False, "error": "Agent 接口未配置 AGENT_API_TOKEN"})
            return False
        supplied = self.headers.get("Authorization", "")
        expected = "Bearer " + AGENT_API_TOKEN
        if not hmac.compare_digest(supplied, expected):
            self._send(401, {"ok": False, "error": "Agent 接口认证失败"})
            return False
        return True

    @staticmethod
    def _time_text(value: Any) -> str:
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", value):
            raise ValueError("time 必须使用 YYYY-MM-DD HH:mm:ss")
        try:
            datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        except ValueError as exc:
            raise ValueError("time 不是有效日期时间") from exc
        return value

    @staticmethod
    def _inventory_rows(box: int | None) -> list[dict[str, Any]]:
        rows = []
        with app.lock:
            for slot, item in app.slots.items():
                quantity = int(item.get("quantity", 0))
                name = str(item.get("item", "")).strip()
                if (box is not None and slot != box) or not name or quantity <= 0:
                    continue
                timestamp = str(item.get("updated_at", ""))
                try:
                    timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M:%S")
                except ValueError:
                    timestamp = ""
                rows.append({"box": slot, "name": name, "quantity": quantity, "time": timestamp})
        return rows

    def do_GET(self) -> None:
        if not self._authorized():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/agent/habits":
            self._send(200, {"ok": True, **habit_memory.get()})
            return
        if parsed.path == "/agent/status":
            snapshot = app.state()
            self._send(200, {
                "ok": True,
                "hardware_mode": snapshot["hardware_mode"],
                "protocol": snapshot["protocol"],
                "command_semantic_mode": "offline-rules",
                "serial_port": snapshot["serial_port"],
                "serial_baud": snapshot["serial_baud"],
                "hardware_check": snapshot["hardware_check"],
                "doors": snapshot["doors"],
                "slots": snapshot["slots"],
                "alerts": snapshot["alerts"],
                "photo_capture": face_memory.status(),
            })
            return
        if parsed.path == "/agent/history":
            query = parse_qs(parsed.query)
            item = str((query.get("item") or [""])[0]).strip()
            raw_slot = str((query.get("box") or [""])[0]).strip()
            raw_limit = str((query.get("limit") or ["200"])[0]).strip()
            if raw_slot and not re.fullmatch(r"[1-4]", raw_slot):
                self._send(400, {"ok": False, "error": "box 必须是 1-4"})
                return
            if not re.fullmatch(r"[1-9]\d{0,2}", raw_limit) or int(raw_limit) > 200:
                self._send(400, {"ok": False, "error": "limit 必须是 1-200"})
                return
            rows = app.search_memory(item=item, slot=int(raw_slot) if raw_slot else None)
            self._send(200, {"ok": True, "records": rows[:int(raw_limit)]})
            return
        if parsed.path == "/agent/photos":
            records = face_memory.list_records()
            for record in records:
                record_id = str(record.get("id", ""))
                record["images"] = [f"/agent/photos/{record_id}/image/{index}"
                                    for index, _ in enumerate(record.get("images", []))]
            self._send(200, {"ok": True, "records": records, "config": face_memory.status()})
            return
        image_match = re.fullmatch(r"/agent/photos/([a-f0-9]{32})/image/(\d+)", parsed.path)
        if image_match:
            image = face_memory.image(image_match.group(1), int(image_match.group(2)))
            if image is None:
                self._send(404, {"ok": False, "error": "照片不存在或已过期"})
            else:
                self._send_image(200, image)
            return
        if parsed.path != "/agent/inventory":
            self._send(404, {"ok": False, "error": "没有找到这个地址"})
            return
        values = parse_qs(parsed.query).get("box", [])
        box = None
        if values:
            if len(values) != 1 or not re.fullmatch(r"[1-4]", values[0]):
                self._send(400, {"ok": False, "error": "box 必须是 1-4 的整数"})
                return
            box = int(values[0])
        self._send(200, self._inventory_rows(box))

    @staticmethod
    def _sync_fingerprint(event_type: str, expected_revision: int, payload: dict[str, Any]) -> str:
        canonical = json.dumps({"type": event_type, "expected_revision": expected_revision,
                               "payload": payload}, ensure_ascii=False, sort_keys=True,
                              separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _sync_events(self, request_payload: dict[str, Any]) -> None:
        events = request_payload.get("events")
        if not isinstance(events, list) or not 1 <= len(events) <= 100:
            raise ValueError("events 必须是 1-100 项数组")
        supported = {"habits.replace", "item.update", "reminders.set"}
        seen: dict[str, str] = {}
        prepared = []
        for index, event in enumerate(events):
            if not isinstance(event, dict):
                raise ValueError(f"events[{index}] 必须是对象")
            event_id, event_type = event.get("event_id"), event.get("type")
            expected_revision, event_payload = event.get("expected_revision"), event.get("payload")
            if not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", event_id):
                raise ValueError(f"events[{index}].event_id 格式无效")
            if event_type not in supported:
                raise ValueError(f"events[{index}].type 不支持；离线队列仅接受习惯、物品资料和提醒设置")
            if type(expected_revision) is not int or expected_revision < 0:
                raise ValueError(f"events[{index}].expected_revision 必须是非负整数")
            if not isinstance(event_payload, dict):
                raise ValueError(f"events[{index}].payload 必须是对象")
            fingerprint = self._sync_fingerprint(event_type, expected_revision, event_payload)
            if event_id in seen and seen[event_id] != fingerprint:
                raise ValueError("同一批次内 event_id 不得对应不同内容")
            seen[event_id] = fingerprint
            prepared.append((event_id, event_type, expected_revision, event_payload, fingerprint))

        results = []
        for event_id, event_type, expected_revision, event_payload, fingerprint in prepared:
            try:
                with app.lock:
                    receipt = app.agent_request_receipts.get(event_id)
                    if receipt:
                        if not hmac.compare_digest(str(receipt.get("fingerprint", "")), fingerprint):
                            results.append({"event_id": event_id, "status": "conflict",
                                            "code": "event_id_reused"})
                            continue
                        original = dict(receipt.get("response", {}))
                        results.append({"event_id": event_id, "status": "duplicate",
                                        "revision": original.get("revision")})
                        continue
                    if event_type == "habits.replace":
                        result = habit_memory.replace(event_payload.get("habits"),
                                                      expected_revision=expected_revision, event_id=event_id)
                        results.append({"event_id": event_id,
                                        "status": "duplicate" if result.get("duplicate") else "applied",
                                        "revision": result["revision"]})
                        continue
                    box = event_payload.get("box", event_payload.get("slot"))
                    if type(box) is not int or box not in app.slots:
                        raise ValueError("box 必须是 1-4 的整数")
                    version_key = "item_revision" if event_type == "item.update" else "reminders_revision"
                    current_revision = int(app.slots[box].get(version_key, 0))
                    if current_revision != expected_revision:
                        results.append({"event_id": event_id, "status": "conflict",
                                        "code": "revision_conflict", "current_revision": current_revision})
                        continue
                    if event_type == "item.update":
                        app.update_slot_item({**event_payload, "box": box}, source="手机离线同步",
                                             expected_revision=expected_revision,
                                             agent_event_id=event_id,
                                             agent_request_fingerprint=fingerprint)
                    else:
                        reminder_payload = {**event_payload, "slot": box}
                        app.set_inventory_reminders(reminder_payload, expected_revision=expected_revision,
                                                    agent_event_id=event_id,
                                                    agent_request_fingerprint=fingerprint)
                    results.append({"event_id": event_id, "status": "applied",
                                    "revision": int(app.slots[box].get(version_key, 0))})
            except HabitConflictError as exc:
                results.append({"event_id": event_id, "status": "conflict",
                                "code": "revision_conflict", "current_revision": exc.current_revision})
            except ValueError as exc:
                text = str(exc)
                if text.startswith("revision_conflict:"):
                    _, resource, current = text.split(":", 2)
                    results.append({"event_id": event_id, "status": "conflict",
                                    "code": "revision_conflict", "resource": resource,
                                    "current_revision": int(current)})
                else:
                    results.append({"event_id": event_id, "status": "rejected", "error": text})
        self._send(200, {"ok": True, "results": results})

    def do_POST(self) -> None:
        if not self._authorized():
            return
        path = urlparse(self.path).path
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 65536:
                raise ValueError("请求体过大")
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("请求体必须是 JSON 对象")
            if path == "/agent/assistant/chat":
                question = payload.get("message")
                if not isinstance(question, str) or not question.strip() or len(question) > 1000:
                    raise ValueError("message 必须是 1-1000 个字符")
                model = app.semantic_model
                if model is None:
                    self._send(409, {"ok": False, "error": "请先配置并启用松果 AI API。"})
                    return
                snapshot = app.state()
                current_data = {
                    "hardware_mode": snapshot.get("hardware_mode"),
                    "door_status": snapshot.get("doors", {}),
                    "inventory": app.pineacam_inventory(),
                    "habits": habit_memory.get(),
                    "recent_records": app.search_memory()[:20],
                    "data_source": "本地储物柜后端当前数据；习惯来自同一份 habit_memory.json",
                }
                try:
                    reply = model.chat(question.strip(), current_data)
                except ValueError as exc:
                    self._send(502, {"ok": False, "error": str(exc)})
                    return
                self._send(200, {"ok": True, "reply": reply})
                return
            if path == "/agent/habits":
                event_id = payload.get("event_id")
                expected_revision = payload.get("expected_revision")
                if not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", event_id):
                    raise ValueError("event_id 必须为 1-128 位字母、数字或 . _ : -")
                if type(expected_revision) is not int or expected_revision < 0:
                    raise ValueError("expected_revision 必须是非负整数")
                try:
                    result = habit_memory.replace(payload.get("habits"),
                                                  expected_revision=expected_revision, event_id=event_id)
                except HabitConflictError as exc:
                    self._send(409, {"ok": False, "error": "revision_conflict", "message": str(exc),
                                     "current_revision": exc.current_revision, "current": exc.current})
                    return
                self._send(200, {"ok": True, "event_id": event_id, **result})
                return
            if path == "/agent/sync":
                self._sync_events(payload)
                return
            if path == "/agent/habits/open":
                self._send(200, app.open_habit_scene(payload))
                return
            if path == "/agent/command":
                text = payload.get("text")
                if not isinstance(text, str) or not text.strip() or len(text) > 1000:
                    raise ValueError("text 必须是 1-1000 个字符")
                try:
                    result = app.command(text.strip(), offline_only=True)
                except (ValueError, TimeoutError, RuntimeError, OSError) as exc:
                    self._send(502, {"ok": False, "error": str(exc)})
                    return
                response = {
                    "ok": True,
                    "intent": result.get("intent", "clarify"),
                    "slot": result.get("slot"),
                    "reply": result.get("reply", "需要进一步确认。"),
                    "hardware_mode": result["state"]["hardware_mode"],
                    "hardware": result.get("hardware"),
                }
                for key in ("routine", "suggestions", "habit_revision", "plan_id", "summary",
                            "door_actions_allowed"):
                    if key in result:
                        response[key] = result[key]
                self._send(200, response)
                return
            if path == "/agent/status/read":
                snapshot = app.state()
                self._send(200, {"ok": True, "state": snapshot})
                return
            if path == "/agent/item":
                box = payload.get("box")
                event_id = payload.get("event_id")
                if type(box) is not int or box not in app.slots:
                    raise ValueError("box 必须是 1-4 的整数")
                if not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", event_id):
                    raise ValueError("event_id 必须为 1-128 位字母、数字或 . _ : -")
                raw_name = payload.get("name", payload.get("item", ""))
                raw_category = payload.get("category", "")
                raw_desc = payload.get("desc", "")
                if not all(isinstance(value, str) for value in (raw_name, raw_category, raw_desc)):
                    raise ValueError("name、category 和 desc 必须是字符串")
                normalized = {
                    "box": box,
                    "name": raw_name.strip(),
                    "category": raw_category.strip(),
                    "desc": raw_desc.strip(),
                }
                fingerprint = hashlib.sha256(json.dumps(
                    normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")).hexdigest()
                with app.lock:
                    receipt = app.agent_request_receipts.get(event_id)
                    if receipt:
                        if not hmac.compare_digest(str(receipt.get("fingerprint", "")), fingerprint):
                            self._send(409, {"ok": False, "error": "event_id 已用于不同内容"})
                            return
                        response = dict(receipt.get("response", {"ok": True, "event_id": event_id}))
                        response["duplicate"] = True
                        self._send(200, response)
                        return
                    updated = app.update_slot_item({**normalized, "box": box})
                    response = {"ok": True, "event_id": event_id, "message": updated["message"]}
                    app.agent_request_receipts[event_id] = {
                        "fingerprint": fingerprint,
                        "response": response,
                        "recorded_at": app._timestamp(),
                    }
                    app._persist_state()
                self._send(200, response)
                return
            if path == "/agent/reminders":
                self._send(200, {"ok": True, **app.set_inventory_reminders(payload)})
                return
            if path == "/agent/photos/config":
                enabled = payload.get("enabled")
                if type(enabled) is not bool:
                    raise ValueError("enabled 必须是布尔值")
                self._send(200, {"ok": True, "config": face_memory.configure(enabled)})
                return
            if path == "/agent/photos/delete":
                record_id = payload.get("record_id")
                if not isinstance(record_id, str) or not re.fullmatch(r"[a-f0-9]{32}", record_id):
                    raise ValueError("record_id 无效")
                if not face_memory.delete(record_id):
                    self._send(404, {"ok": False, "error": "记录不存在或已过期"})
                    return
                self._send(200, {"ok": True, "deleted": True})
                return
            if path == "/agent/inventory/read":
                raw_box = payload.get("box")
                if raw_box is None:
                    box = None
                elif type(raw_box) is int and 1 <= raw_box <= 4:
                    box = raw_box
                else:
                    raise ValueError("box 必须是 1-4 的整数")
                self._send(200, self._inventory_rows(box))
                return
            if path != "/agent/inventory":
                self._send(404, {"ok": False, "error": "没有找到这个地址"})
                return
            box = payload.get("box")
            quantity = payload.get("quantity")
            name = payload.get("name")
            status = payload.get("status")
            event_id = payload.get("event_id") or self.headers.get("Idempotency-Key", "")
            occurred_at = self._time_text(payload.get("time"))
            if type(box) is not int or not 1 <= box <= 4:
                raise ValueError("box 必须是 1-4 的整数")
            if type(quantity) is not int or not 1 <= quantity <= 100000:
                raise ValueError("quantity 必须是 1-100000 的整数")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
                raise ValueError("name 必须是 1-120 个字符")
            if status not in {"in", "out"}:
                raise ValueError("status 必须是 in 或 out")
            if event_id and (not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", event_id)):
                raise ValueError("event_id 必须为 1-128 位字母、数字或 . _ : -")
            confirmed_by_user = payload.get("confirmed_by_user", False)
            if type(confirmed_by_user) is not bool:
                raise ValueError("confirmed_by_user 必须是布尔值")
            if status == "out" and not confirmed_by_user:
                self._send(409, {
                    "ok": False,
                    "error": "取出上报需要 confirmed_by_user=true；Agent 报告不等于传感器检测或用户确认，库存未变更",
                })
                return
            normalized = {"box": box, "status": status, "name": name.strip(),
                          "quantity": quantity, "time": occurred_at}
            if status == "out":
                normalized["confirmed_by_user"] = confirmed_by_user
            fingerprint = hashlib.sha256(json.dumps(
                normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")).hexdigest()
            receipt_id = event_id or f"legacy:{fingerprint}"
            with app.lock:
                receipt = app.agent_request_receipts.get(receipt_id)
                if receipt:
                    if not hmac.compare_digest(str(receipt.get("fingerprint", "")), fingerprint):
                        self._send(409, {"ok": False, "error": "event_id 已用于不同内容"})
                        return
                    response = dict(receipt.get("response", {"ok": True, "event_id": receipt_id}))
                    response["duplicate"] = True
                    self._send(200, response)
                    return
                app.confirm_inventory(
                    {"operation": "store" if status == "in" else "take",
                     "slot": box, "item": name.strip(), "quantity": quantity},
                    source=("Agent API·用户明确确认" if status == "out" else AGENT_SOURCE),
                    occurred_at=occurred_at,
                    photo_event="user_confirmed_take",
                    user_confirmed=confirmed_by_user,
                    agent_event_id=receipt_id,
                    agent_request_fingerprint=fingerprint,
                )
                response = dict(app.agent_request_receipts[receipt_id]["response"])
            self._send(200, response)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send(400, {"ok": False, "error": str(exc)})
        except (TimeoutError, RuntimeError, OSError) as exc:
            self._send(502, {"ok": False, "error": str(exc) if path == "/agent/command" else "设备或媒体操作失败"})
        except Exception:
            self._send(500, {"ok": False, "error": "库存处理失败，请检查本机服务日志"})

    def log_message(self, fmt: str, *args: Any) -> None:
        return


if __name__ == "__main__":
    print(f"42Box 后端运行在 http://{HOST}:{PORT}/")
    print(f"硬件模式：{app.state()['hardware_mode']}")
    legacy_server = None
    if LEGACY_API_ENABLED:
        try:
            legacy_server = create_legacy_server(LEGACY_HOST, LEGACY_PORT, app, LEGACY_QUEUE_FILE, face_memory)
            threading.Thread(target=legacy_server.serve_forever, daemon=True, name="legacy-mobile-api").start()
            print(f"旧版手机接口兼容层运行在 http://{LEGACY_HOST}:{LEGACY_PORT}/")
        except OSError as exc:
            print(f"旧版手机接口启动失败：{exc}")
            if legacy_server:
                legacy_server.server_close()
                legacy_server = None
    agent_server = None
    if AGENT_API_TOKEN:
        try:
            agent_server = ThreadingHTTPServer((AGENT_HOST, AGENT_PORT), AgentInventoryHandler)
            threading.Thread(target=agent_server.serve_forever, daemon=True, name="agent-inventory-api").start()
            print(f"Agent 库存接口运行在 http://{AGENT_HOST}:{AGENT_PORT}/agent/inventory")
        except OSError as exc:
            print(f"Agent 库存接口启动失败：{exc}")
            if agent_server:
                agent_server.server_close()
                agent_server = None
    else:
        print("Agent 库存接口未启动；配置 AGENT_API_TOKEN 后可启用。")
    web_server = ThreadingHTTPServer((HOST, PORT), Handler)
    try:
        web_server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        web_server.server_close()
        if agent_server:
            agent_server.shutdown()
            agent_server.server_close()
        if legacy_server:
            legacy_server.shutdown()
            legacy_server.server_close()
