"""AI 智能储物柜 MVP 后端。

默认使用模拟硬件。真实联调时可设置 HARDWARE_MODE=serial、SERIAL_PORT 和 SERIAL_BAUD，
并安装 pyserial；业务层不需要修改。
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from audio import Microphone, transcribe_wav_bytes
from vision import vision
from protocol import ACK, CONTROL, KEEP, QUERY, STATUS, build_frame, validate_reply
from pineacam_api import PineaChatCompletions, PineaModelConfig
from face_memory import FaceMemory

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
DATA_DIR = ROOT / "data"
STATE_FILE = DATA_DIR / "locker_state.json"
PINEACAM_MEMORY_FILE = Path(os.getenv("PINEACAM_MEMORY_FILE", str(DATA_DIR / "locker_memory.json"))).expanduser()
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))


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

    def query_door(self, slot: int) -> dict[str, Any]:
        request = build_frame(QUERY, slot, 0, 0)
        return {"slot": slot, "open": self.doors[slot], "hardware": "sim",
                "protocol": "pinea-7byte-v1", "sent_frame": " ".join(f"{b:02X}" for b in request),
                "status_frame": frame(STATUS, slot, int(self.doors[slot]), 0), "ack_frame": None,
                "confirmed": True}

    def open_door(self, slot: int) -> dict[str, Any]:
        request = build_frame(CONTROL, slot, 1, KEEP)
        self.doors[slot] = True
        return {"slot": slot, "open": True, "hardware": "sim", "protocol": "pinea-7byte-v1",
                "sent_frame": " ".join(f"{b:02X}" for b in request),
                "ack_frame": frame(ACK, slot, 1, KEEP), "status_frame": frame(STATUS, slot, 1, 0), "confirmed": True}

    def close_door(self, slot: int) -> dict[str, Any]:
        request = build_frame(CONTROL, slot, 0, KEEP)
        self.doors[slot] = False
        return {"slot": slot, "open": False, "hardware": "sim", "protocol": "pinea-7byte-v1",
                "sent_frame": " ".join(f"{b:02X}" for b in request),
                "ack_frame": frame(ACK, slot, 0, KEEP), "status_frame": frame(STATUS, slot, 0, 0), "confirmed": True}


class SerialHardwareAdapter(HardwareAdapter):
    """松果实验台 7 字节协议：控制回 ACK，查询回 STATUS。"""

    def __init__(self, port: str, baud: int, doors: dict[int, bool | None]):
        try:
            import serial  # type: ignore
        except ImportError as exc:
            raise RuntimeError("使用串口模式需要先安装 pyserial") from exc
        self.serial = serial.Serial(port, baudrate=baud, timeout=1)
        self.doors = doors
        self._io_lock = threading.Lock()
        self.port = port
        self.baud = baud

    @staticmethod
    def _hex(packet: bytes) -> str:
        return " ".join(f"{b:02X}" for b in packet)

    def _exchange(self, request: bytes, expected_kind: int, slot: int) -> tuple[bytes, Any]:
        with self._io_lock:
            self.serial.reset_input_buffer()
            written = self.serial.write(request)
            if written != len(request):
                raise OSError(f"串口只发送了 {written}/{len(request)} 字节")
            self.serial.flush()
            # Resynchronize on FE EF, then read the remaining five bytes.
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
        return packet, reply

    def _query(self, slot: int) -> dict[str, Any]:
        request = build_frame(QUERY, slot, 0, 0)
        reply_packet, reply = self._exchange(request, STATUS, slot)
        if reply.door not in (0, 1):
            raise ValueError("STATUS 未提供有效门磁状态，门状态未知")
        self.doors[slot] = bool(reply.door)
        return {"slot": slot, "open": bool(reply.door), "hardware": "serial",
                "protocol": "pinea-7byte-v1", "port": self.port, "baud": self.baud,
                "sent_frame": self._hex(request), "status_frame": self._hex(reply_packet),
                "ack_frame": None, "confirmed": True}

    def query_door(self, slot: int) -> dict[str, Any]:
        return self._query(slot)

    def _control(self, slot: int, door: int) -> dict[str, Any]:
        before = self._query(slot)
        request = build_frame(CONTROL, slot, door, KEEP)
        ack_packet, _ = self._exchange(request, ACK, slot)
        status = self._query(slot)
        expected = bool(door)
        if status["open"] != expected:
            raise RuntimeError(f"控制 ACK 已收到，但门磁未确认{ '打开' if expected else '关闭' }")
        status["sent_frame"] = self._hex(request)
        status["ack_frame"] = self._hex(ack_packet)
        status["previous_open"] = before["open"]
        status["pre_status_frame"] = before["status_frame"]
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
            1: {"item": "", "quantity": 0, "category": "", "desc": "", "updated_at": ""},
            2: {"item": "", "quantity": 0, "category": "", "desc": "", "updated_at": ""},
            3: {"item": "钥匙", "quantity": 1, "category": "日用", "desc": "", "updated_at": ""},
            4: {"item": "", "quantity": 0, "category": "", "desc": "", "updated_at": ""},
        }
        self.action_count = 0
        self._door_monitor_last: dict[int, bool | None] = {slot: None for slot in range(1, 5)}
        self._capture_latched: dict[int, bool] = {slot: False for slot in range(1, 5)}
        self._door_monitor_stop = threading.Event()
        self.semantic_model: PineaChatCompletions | None = None
        if os.getenv("PINEACAM_API_ENABLED", "0").lower() in {"1", "true", "yes"}:
            try:
                self.semantic_model = PineaChatCompletions(PineaModelConfig(
                    os.getenv("PINEACAM_BASE_URL", ""), os.getenv("PINEACAM_MODEL", ""), os.getenv("PINEACAM_API_KEY", "")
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
                os.getenv("SERIAL_PORT", "COM3"), int(os.getenv("SERIAL_BAUD", "115200")), self.doors
            )
        else:
            self.hardware = SimulatedHardwareAdapter(self.doors)

    def start_door_monitor(self) -> None:
        if isinstance(self.hardware, SerialHardwareAdapter):
            threading.Thread(target=self._door_monitor_loop, daemon=True, name="locker-door-monitor").start()

    def _register_open_transition(self, slot: int, previous_open: bool | None) -> dict[str, Any] | None:
        if self.doors.get(slot) is False:
            self._capture_latched[slot] = False
            return None
        if previous_open is not False or self._capture_latched.get(slot, False):
            return None
        inventory = self.slots[slot]
        if not inventory.get("item") or int(inventory.get("quantity", 0)) <= 0:
            return None
        self._capture_latched[slot] = True
        record = face_memory.schedule(slot, str(inventory.get("item", "")))
        if record:
            self.log("face_capture", "检测到有库存柜格从关闭变为打开，已启动本地抓拍",
                     slot=slot, record_id=record["id"])
        return record

    def _door_monitor_loop(self) -> None:
        try:
            interval = max(0.2, min(10.0, float(os.getenv("DOOR_POLL_INTERVAL_SECONDS", "1.0"))))
        except ValueError:
            interval = 1.0
        while not self._door_monitor_stop.wait(interval):
            if not isinstance(self.hardware, SerialHardwareAdapter):
                return
            for slot in range(1, 5):
                with self.lock:
                    inventory = self.slots[slot]
                    occupied = bool(inventory.get("item")) and int(inventory.get("quantity", 0)) > 0
                    if not occupied:
                        self._door_monitor_last[slot] = self.doors.get(slot)
                        continue
                    previous = self._door_monitor_last[slot]
                try:
                    status = self.hardware.query_door(slot)
                except Exception:
                    with self.lock:
                        self.doors[slot] = None
                        self.log("door_monitor", "门磁轮询失败，状态未知", slot=slot)
                    continue
                with self.lock:
                    self.doors[slot] = status["open"]
                    self._door_monitor_last[slot] = status["open"]
                    self._register_open_transition(slot, previous)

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
                        "quantity": max(0, int(saved_slot.get("quantity", 1 if occupied else 0))) if occupied else 0,
                        "category": str(saved_slot.get("category", "")),
                        "desc": str(saved_slot.get("desc", "")),
                        "updated_at": str(saved_slot.get("updated_at", "")),
                    }
            self.action_count = max(0, int(saved.get("action_count", 0)))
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
        STATE_FILE.write_text(json.dumps({
            "doors": {str(k): {"open": v} for k, v in self.doors.items()},
            "slots": {str(k): v for k, v in self.slots.items()},
            "action_count": self.action_count,
            "nutrition": self.nutrition,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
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

    def state(self) -> dict[str, Any]:
        with self.lock:
            return {
                "hardware_mode": "serial" if isinstance(self.hardware, SerialHardwareAdapter) else "sim",
                "protocol": "pinea-7byte-v1",
                "semantic_mode": "model-api" if self.semantic_model else "offline-rules",
                "serial_port": getattr(self.hardware, "port", None),
                "serial_baud": getattr(self.hardware, "baud", None),
                "doors": {str(k): {"open": v} for k, v in self.doors.items()},
                "slots": {str(k): v.copy() for k, v in self.slots.items()},
                "action_count": self.action_count,
                "nutrition": {name: value.copy() for name, value in self.nutrition.items()},
                "logs": self.logs[-30:],
            }

    def pineacam_status(self) -> dict[str, Any]:
        """Expose PineCam's documented numeric door state (0/1/255)."""
        with self.lock:
            status_code = {slot: 255 if opened is None else int(opened) for slot, opened in self.doors.items()}
            return {
                "protocol": "pinea-7byte-v1",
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

    def log(self, event: str, message: str, **extra: Any) -> None:
        self.logs.append({"time": time.strftime("%H:%M:%S"), "event": event, "message": message, **extra})
        self.logs = self.logs[-100:]

    @staticmethod
    def get_slot(text: str) -> int | None:
        match = re.search(r"([1-4])\s*号|([一二三四])\s*号", text)
        if not match:
            return None
        if match.group(1):
            return int(match.group(1))
        return {"一": 1, "二": 2, "三": 3, "四": 4}[match.group(2)]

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

    def interpret(self, text: str) -> dict[str, Any]:
        text = text.strip()
        explicit_slot = self.get_slot(text)
        item_slot, item = self.find_item_slot(text)
        slot = explicit_slot or item_slot
        query_words = ("吗", "是否", "开着", "关着", "开没开", "状态", "看看", "查一下", "有没有关", "有没有开")
        open_words = ("打开", "开门", "开启")
        close_words = ("关上", "关好", "关闭", "关门")
        store_words = ("存入", "收在", "放进", "放到", "放入")
        take_words = ("取出", "拿出", "拿走", "给我", "取一下")
        door_request = any(word in text for word in ("门", "柜门", "开着", "关着", "开门", "关门", "打开", "关闭", "柜门状态"))
        if self.semantic_model and door_request:
            action, model_slot = self.semantic_model.interpret(text)
            if action == "clarify" or model_slot is None:
                return {"intent": "clarify", "reply": "松果语义模型建议先确认动作或格号；本次没有控制柜门。", "semantic_source": "pinea-model-api"}
            mapped = {"query": "query_door", "open": "open_door", "close": "close_door"}[action]
            return {"intent": mapped, "slot": model_slot,
                    "reply": f"松果模型识别为{model_slot}号门的{action}操作。",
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
            return {"intent": "store_item", "slot": slot, "item": item or self.extract_item(text), "reply": "识别为存入，请确认物品和格子后提交。"}
        if any(word in text for word in take_words):
            return {"intent": "take_item", "slot": slot, "item": item or self.extract_item(text), "reply": "识别为取出，请确认取出后更新库存。"}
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

    def command(self, text: str) -> dict[str, Any]:
        with self.lock:
            result = self.interpret(text)
            intent = result["intent"]
            if intent == "query_door":
                slot = result["slot"]
                previous_state = self.doors[slot]
                try:
                    hardware = self.hardware.query_door(slot)
                except Exception:
                    if isinstance(self.hardware, SerialHardwareAdapter):
                        self.doors[slot] = None
                    raise
                self._door_monitor_last[slot] = hardware["open"]
                face_record = self._register_open_transition(slot, previous_state)
                if face_record:
                    result["face_record"] = face_record
                result["reply"] = f"{slot}号门目前{'开着' if hardware['open'] else '关着'}，门没有动作。"
                result["hardware"] = hardware
            elif intent == "open_door":
                # 明确动作命令直接执行；查询命令永远不会进入这里。
                slot = result["slot"]
                previous_state = self.doors[slot]
                try:
                    hardware = self.hardware.open_door(slot)
                except Exception:
                    if isinstance(self.hardware, SerialHardwareAdapter):
                        self.doors[slot] = None
                    raise
                baseline = hardware.get("previous_open", previous_state)
                changed = baseline is False and hardware["open"] is True
                self.doors[slot] = hardware["open"]
                if changed:
                    self.action_count += 1
                result["reply"] = f"已确认打开{slot}号门（门磁已反馈）。"
                result["hardware"] = hardware
                self._door_monitor_last[slot] = hardware["open"]
                face_record = self._register_open_transition(slot, baseline)
                result["face_record"] = face_record
                self.log("open_door", result["reply"], slot=slot)
                self._persist_state()
            elif intent == "close_door":
                slot = result["slot"]
                previous_state = self.doors[slot]
                try:
                    hardware = self.hardware.close_door(slot)
                except Exception:
                    if isinstance(self.hardware, SerialHardwareAdapter):
                        self.doors[slot] = None
                    raise
                baseline = hardware.get("previous_open", previous_state)
                changed = baseline is True and hardware["open"] is False
                self.doors[slot] = hardware["open"]
                self._door_monitor_last[slot] = hardware["open"]
                self._capture_latched[slot] = False
                if changed:
                    self.action_count += 1
                result["reply"] = f"已确认关闭{slot}号门（门磁已反馈）。"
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

    def confirm_inventory(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            operation = payload.get("operation")
            slot = int(payload.get("slot", 0))
            item = str(payload.get("item", "")).strip()
            quantity = max(1, int(payload.get("quantity", 1)))
            if slot not in self.slots or not item or operation not in {"store", "take"}:
                raise ValueError("请提供正确的存取操作、物品和 1-4 号格")
            current = self.slots[slot]
            if operation == "store":
                if current["item"] and current["item"] != item:
                    raise ValueError(f"{slot}号格已有{current['item']}，不能直接混放")
                current["item"] = item
                current["quantity"] += quantity
                current["category"] = str(payload.get("category", current.get("category", "")))[:80]
                current["desc"] = str(payload.get("desc", current.get("desc", "")))[:300]
                current["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                message = f"已确认把{quantity}件{item}存入{slot}号格。"
            else:
                if current["item"] != item or current["quantity"] < quantity:
                    raise ValueError(f"{slot}号格没有足够的{item}")
                current["quantity"] -= quantity
                if current["quantity"] == 0:
                    current["item"] = ""
                    current["category"] = ""
                    current["desc"] = ""
                current["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                message = f"已确认取出{quantity}件{item}，库存已更新。"
            self.log("inventory", message, slot=slot, item=item, operation=operation)
            self._persist_state()
            return {"reply": message, "state": self.state()}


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
        if path.startswith("/") and path.count("/") == 1:
            target = FRONTEND / path.lstrip("/")
            if target.exists() and target.is_file():
                content_type = "text/css; charset=utf-8" if target.suffix == ".css" else "application/javascript; charset=utf-8"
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
            payload = json.loads(self.rfile.read(length) or b"{}")
            if path == "/api/pineacam/config":
                self._send(200, app.configure_pineacam_api(payload))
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
            if path == "/api/command":
                text = str(payload.get("text", "")).strip()
                if not text:
                    raise ValueError("请输入一句话")
                self._send(200, app.command(text))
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
                result = app.confirm_inventory(payload)
                result["inventory"] = app.pineacam_inventory()
                self._send(200, result)
                return
            if path == "/api/nutrition/estimate":
                self._send(200, app.estimate_calories(payload))
                return
            if path == "/api/nutrition/barcode":
                self._send(200, app.lookup_food_barcode(payload))
                return
            self._send(404, {"error": "没有找到这个地址"})
        except (ValueError, TimeoutError, RuntimeError) as exc:
            self._send(502 if isinstance(exc, (TimeoutError, RuntimeError)) else 400,
                       {"error": str(exc), "door_state": "unknown"})
        except Exception as exc:
            self._send(500, {"error": str(exc)})

    def log_message(self, fmt: str, *args: Any) -> None:
        return


if __name__ == "__main__":
    print(f"AI 智能储物柜运行在 http://{HOST}:{PORT}/")
    print(f"硬件模式：{app.state()['hardware_mode']}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
