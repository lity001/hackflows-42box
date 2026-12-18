"""AI 智能储物柜 MVP 后端。

默认使用模拟硬件。真实联调时可设置 HARDWARE_MODE=serial、SERIAL_PORT 和 SERIAL_BAUD，
并安装 pyserial；业务层不需要修改。
"""
from __future__ import annotations

import json
import os
import re
import threading
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from audio import Microphone, transcribe_wav_bytes
from vision import vision

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))


def crc8(data: bytes) -> int:
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = ((value << 1) ^ 0x07) & 0xFF if value & 0x80 else (value << 1) & 0xFF
    return value


def frame(message_type: int, slot: int, door: int, lamp: int) -> str:
    body = bytes([message_type, slot, door, lamp])
    return "FE EF " + " ".join(f"{b:02X}" for b in body) + f" {crc8(body):02X}"


class HardwareAdapter:
    def query_door(self, slot: int) -> dict[str, Any]:
        raise NotImplementedError

    def open_door(self, slot: int) -> dict[str, Any]:
        raise NotImplementedError


class SimulatedHardwareAdapter(HardwareAdapter):
    def __init__(self, doors: dict[int, bool]):
        self.doors = doors

    def query_door(self, slot: int) -> dict[str, Any]:
        return {"slot": slot, "open": self.doors[slot], "frame": frame(0x02, slot, 0x00, 0x00)}

    def open_door(self, slot: int) -> dict[str, Any]:
        self.doors[slot] = True
        return {"slot": slot, "open": True, "frame": frame(0x01, slot, 0x01, 0xFF)}


class SerialHardwareAdapter(HardwareAdapter):
    """对接材料中的 7 字节草案；实际回包格式需与硬件队友确认。"""

    def __init__(self, port: str, baud: int, doors: dict[int, bool]):
        try:
            import serial  # type: ignore
        except ImportError as exc:
            raise RuntimeError("使用串口模式需要先安装 pyserial") from exc
        self.serial = serial.Serial(port, baudrate=baud, timeout=1)
        self.doors = doors

    def _send(self, message_type: int, slot: int, door: int, lamp: int) -> str:
        body = bytes([0xFE, 0xEF, message_type, slot, door, lamp])
        packet = body + bytes([crc8(body[2:])])
        self.serial.write(packet)
        return " ".join(f"{b:02X}" for b in packet)

    def query_door(self, slot: int) -> dict[str, Any]:
        sent = self._send(0x02, slot, 0x00, 0x00)
        # 真实回包字段需按适配器协议解析；先保留本地已知状态。
        return {"slot": slot, "open": self.doors[slot], "frame": sent, "hardware": "serial"}

    def open_door(self, slot: int) -> dict[str, Any]:
        sent = self._send(0x01, slot, 0x01, 0xFF)
        self.doors[slot] = True
        return {"slot": slot, "open": True, "frame": sent, "hardware": "serial"}


class LockerApp:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.doors = {slot: False for slot in range(1, 5)}
        self.slots: dict[int, dict[str, Any]] = {
            1: {"item": "", "quantity": 0},
            2: {"item": "", "quantity": 0},
            3: {"item": "钥匙", "quantity": 1},
            4: {"item": "", "quantity": 0},
        }
        self.action_count = 0
        self.logs: list[dict[str, Any]] = []
        mode = os.getenv("HARDWARE_MODE", "sim").lower()
        if mode == "serial":
            self.hardware: HardwareAdapter = SerialHardwareAdapter(
                os.getenv("SERIAL_PORT", "COM3"), int(os.getenv("SERIAL_BAUD", "115200")), self.doors
            )
        else:
            self.hardware = SimulatedHardwareAdapter(self.doors)

    def state(self) -> dict[str, Any]:
        with self.lock:
            return {
                "hardware_mode": "serial" if isinstance(self.hardware, SerialHardwareAdapter) else "sim",
                "doors": {str(k): {"open": v} for k, v in self.doors.items()},
                "slots": {str(k): v.copy() for k, v in self.slots.items()},
                "action_count": self.action_count,
                "logs": self.logs[-30:],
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
        slot = self.get_slot(text)
        item_slot, item = self.find_item_slot(text)
        slot = slot or item_slot
        query_words = ("吗", "是否", "开着", "关着", "开没开", "状态", "看看", "查一下", "有没有关", "有没有开")
        open_words = ("打开", "开门", "开启")
        store_words = ("存入", "收在", "放进", "放到", "放入")
        take_words = ("取出", "拿出", "拿走", "给我", "取一下")
        if not slot and any(word in text for word in ("门", "柜门")):
            return {"intent": "clarify", "reply": "请告诉我要操作几号门，例如“3号门开着吗”。"}
        is_query = any(word in text for word in query_words) or text.endswith(("？", "?"))
        if slot and any(word in text for word in open_words) and not is_query:
            return {"intent": "open_door", "slot": slot, "reply": f"可以打开{slot}号门。请点击确认执行。", "requires_confirmation": False}
        if slot and ("门" in text or "门" in text) and is_query:
            return {"intent": "query_door", "slot": slot, "reply": f"正在查询{slot}号门，不会让门动作。"}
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
                hardware = self.hardware.query_door(slot)
                result["reply"] = f"{slot}号门目前{'开着' if hardware['open'] else '关着'}，门没有动作。"
                result["hardware"] = hardware
            elif intent == "open_door":
                # 明确动作命令直接执行；查询命令永远不会进入这里。
                slot = result["slot"]
                hardware = self.hardware.open_door(slot)
                self.action_count += 1
                result["reply"] = f"已打开{slot}号门。"
                result["hardware"] = hardware
                self.log("open_door", result["reply"], slot=slot)
            else:
                self.log("command", text, intent=intent)
            result["text"] = text
            result["state"] = self.state()
            return result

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
                message = f"已确认把{quantity}件{item}存入{slot}号格。"
            else:
                if current["item"] != item or current["quantity"] < quantity:
                    raise ValueError(f"{slot}号格没有足够的{item}")
                current["quantity"] -= quantity
                if current["quantity"] == 0:
                    current["item"] = ""
                message = f"已确认取出{quantity}件{item}，库存已更新。"
            self.log("inventory", message, slot=slot, item=item, operation=operation)
            return {"reply": message, "state": self.state()}


app = LockerApp()
microphone = Microphone()


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, payload: Any, content_type: str = "application/json; charset=utf-8") -> None:
        raw = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/state":
            self._send(200, app.state())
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
                self._send(200, app.confirm_inventory(payload))
                return
            self._send(404, {"error": "没有找到这个地址"})
        except ValueError as exc:
            self._send(400, {"error": str(exc)})
        except Exception as exc:
            self._send(500, {"error": str(exc)})

    def log_message(self, fmt: str, *args: Any) -> None:
        return


if __name__ == "__main__":
    print(f"AI 智能储物柜运行在 http://{HOST}:{PORT}/")
    print(f"硬件模式：{app.state()['hardware_mode']}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
