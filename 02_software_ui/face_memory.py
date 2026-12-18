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

    def schedule(self, slot: int, item: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        now = self._now()
        record = {
            "id": uuid.uuid4().hex,
            "slot": slot,
            "item": str(item)[:120],
            "event": "occupied_door_opened",
            "created_at": now.isoformat(timespec="seconds"),
            "expires_at": (now + timedelta(days=self.RETENTION_DAYS)).isoformat(timespec="seconds"),
            "status": "pending",
            "images": [],
        }
        with self.lock:
            records = self._read()
            records.append(record)
            self._write(records)
        threading.Thread(target=self._capture, args=(record["id"],), daemon=True, name=f"face-capture-{record['id'][:8]}").start()
        return {key: value for key, value in record.items() if key != "images"}

    def _capture(self, record_id: str) -> None:
        try:
            import cv2
            import numpy as np
            with self.capture_lock:
                encoded_frame = self.camera.capture_jpeg(self.camera_index)
            frame = cv2.imdecode(np.frombuffer(encoded_frame, dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                raise RuntimeError("图像解码失败")
            if not self.enabled:
                self._finish(record_id, "cancelled", [])
                return
            height, width = frame.shape[:2]
            model_path = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2026may.onnx"
            detector = cv2.FaceDetectorYN_create("onnx", model_path.read_bytes(), b"", (320, 320), 0.8, 0.3, 5000)
            detector.setInputSize((width, height))
            _, faces = detector.detect(frame)
            if faces is None or len(faces) == 0:
                self._finish(record_id, "no_face", [])
                return
            filenames: list[str] = []
            for index, face in enumerate(faces[:5]):
                x, y, w, h = (int(round(value)) for value in face[:4])
                margin_x, margin_y = int(w * .2), int(h * .2)
                left, top = max(0, x - margin_x), max(0, y - margin_y)
                right, bottom = min(width, x + w + margin_x), min(height, y + h + margin_y)
                ok, output = cv2.imencode(".jpg", frame[top:bottom, left:right], [cv2.IMWRITE_JPEG_QUALITY, 88])
                if not ok:
                    continue
                filename = f"{record_id}-{index}.jpg"
                (self.root / filename).write_bytes(output.tobytes())
                filenames.append(filename)
            self._finish(record_id, "captured" if filenames else "failed", filenames)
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
