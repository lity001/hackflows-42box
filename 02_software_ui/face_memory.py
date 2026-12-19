"""Local face-crop event records with fixed 30-day retention."""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


class FaceMemory:
    RETENTION_DAYS = 30

    def __init__(self, data_dir: Path, camera) -> None:
        self.root = data_dir / "face_records"
        self.index_path = self.root / "records.json"
        self.config_path = self.root / "settings.json"
        self.camera = camera
        self.lock = threading.RLock()
        self.capture_lock = threading.Lock()
        self.cleanup_stop = threading.Event()
        default_enabled = os.getenv("FACE_CAPTURE_ENABLED", "1").lower() not in {"0", "false", "no", "off"}
        self.enabled = default_enabled
        try:
            saved_config = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(saved_config.get("enabled"), bool):
                self.enabled = saved_config["enabled"]
        except (OSError, ValueError, AttributeError):
            pass
        try:
            self.camera_index = max(0, int(os.getenv("CAMERA_INDEX", "0")))
        except ValueError:
            self.camera_index = 0
        self.root.mkdir(parents=True, exist_ok=True)
        self._purge_expired()
        threading.Thread(target=self._cleanup_loop, daemon=True, name="face-record-retention").start()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    def _read(self) -> list[dict[str, Any]]:
        try:
            value = json.loads(self.index_path.read_text(encoding="utf-8"))
            return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []
        except (OSError, ValueError):
            return []

    def _write(self, records: list[dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.index_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.index_path)

    def _safe_image_path(self, filename: str) -> Path | None:
        if not isinstance(filename, str) or Path(filename).name != filename or not re.fullmatch(r"[a-f0-9-]+\.jpg", filename):
            return None
        return self.root / filename

    def _purge_expired(self) -> None:
        now = self._now()
        with self.lock:
            records = self._read()
            retained = []
            for record in records:
                try:
                    expired = datetime.fromisoformat(record["expires_at"]) <= now
                except (KeyError, TypeError, ValueError):
                    expired = True
                if expired:
                    for filename in record.get("images", []):
                        path = self._safe_image_path(filename)
                        if path:
                            path.unlink(missing_ok=True)
                else:
                    retained.append(record)
            if retained != records or not self.index_path.exists():
                self._write(retained)

    def _cleanup_loop(self) -> None:
        while not self.cleanup_stop.wait(60):
            try:
                self._purge_expired()
            except OSError:
                pass

    def status(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "retention_days": self.RETENTION_DAYS,
                "camera_index": self.camera_index, "storage": "本机 face_records 目录"}

    def configure(self, enabled: bool) -> dict[str, Any]:
        with self.lock:
            self.enabled = bool(enabled)
            temporary = self.config_path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"enabled": self.enabled}), encoding="utf-8")
            temporary.replace(self.config_path)
            return self.status()

    def schedule(self, slot: int, item: str, operation_id: str, *,
                 event: str = "user_confirmed_take", source: str = "用户确认（模拟或串口页面）",
                 taken_at: str | None = None, quantity: int = 1) -> dict[str, Any]:
        now = self._now()
        record = {
            "id": uuid.uuid4().hex,
            "operation_id": operation_id,
            "slot": slot,
            "item": str(item)[:120],
            "quantity": max(1, int(quantity)),
            "event": event,
            "source": str(source)[:200],
            "taken_at": taken_at or now.isoformat(timespec="seconds"),
            "created_at": now.isoformat(timespec="seconds"),
            "expires_at": (now + timedelta(days=self.RETENTION_DAYS)).isoformat(timespec="seconds"),
            "status": "pending" if self.enabled else "paused",
            "images": [],
        }
        with self.lock:
            records = self._read()
            records.append(record)
            self._write(records)
        if self.enabled:
            threading.Thread(target=self._capture, args=(record["id"],), daemon=True,
                             name=f"take-photo-{record['id'][:8]}").start()
        return {key: value for key, value in record.items() if key != "images"}

    def _capture(self, record_id: str) -> None:
        try:
            if not self.enabled:
                self._finish(record_id, "paused", [])
                return
            with self.capture_lock:
                photo = self.camera.capture_jpeg(self.camera_index)
            if not photo:
                raise RuntimeError("摄像头没有返回照片")
            if not self.enabled:
                self._finish(record_id, "paused", [])
                return
            filename = f"{record_id}-0.jpg"
            (self.root / filename).write_bytes(photo)
            self._finish(record_id, "captured", [filename])
        except Exception:
            self._finish(record_id, "failed", [])

    def _finish(self, record_id: str, status: str, images: list[str]) -> None:
        with self.lock:
            records = self._read()
            found = False
            for record in records:
                if record.get("id") == record_id:
                    record["status"] = status
                    record["images"] = images
                    if status == "captured":
                        captured_at = self._now()
                        record["captured_at"] = captured_at.isoformat(timespec="seconds")
                        record["expires_at"] = (captured_at + timedelta(days=self.RETENTION_DAYS)).isoformat(timespec="seconds")
                    found = True
                    break
            if found:
                self._write(records)
            else:
                for filename in images:
                    path = self._safe_image_path(filename)
                    if path:
                        path.unlink(missing_ok=True)

    def list_records(self) -> list[dict[str, Any]]:
        self._purge_expired()
        with self.lock:
            records = self._read()
            return [{**record, "images": [f"/api/face-records/{record['id']}/image/{i}" for i, _ in enumerate(record.get("images", []))]}
                    for record in sorted(records, key=lambda row: row.get("created_at", ""), reverse=True)]

    def image(self, record_id: str, index: int) -> bytes | None:
        self._purge_expired()
        with self.lock:
            for record in self._read():
                if record.get("id") == record_id:
                    images = record.get("images", [])
                    if 0 <= index < len(images):
                        path = self._safe_image_path(images[index])
                        if path and path.is_file():
                            return path.read_bytes()
        return None

    def delete(self, record_id: str) -> bool:
        with self.lock:
            records = self._read()
            retained = []
            found = False
            for record in records:
                if record.get("id") == record_id:
                    found = True
                    for filename in record.get("images", []):
                        path = self._safe_image_path(filename)
                        if path:
                            path.unlink(missing_ok=True)
                else:
                    retained.append(record)
            if found:
                self._write(retained)
            return found
