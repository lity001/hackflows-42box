"""Persistent local habit and routine memory for the smart locker."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class HabitConflictError(ValueError):
    def __init__(self, message: str, *, current_revision: int, current: dict[str, Any]):
        super().__init__(message)
        self.current_revision = current_revision
        self.current = current


class HabitMemory:
    """Stores user-defined scene triggers on the box, independent of the browser."""

    MAX_ROUTINES = 50
    MAX_LIST_ITEMS = 20
    MAX_TEXT = 120
    MAX_RECEIPTS = 2000

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.revision = 0
        self.data: dict[str, Any] = {"wakeName": "", "routines": []}
        self.receipts: dict[str, dict[str, Any]] = {}
        self._load()

    @staticmethod
    def _normalize_text(value: str) -> str:
        return re.sub(r"[\s，,。.!！?？、：:]", "", value.casefold())

    @staticmethod
    def _clean_string(value: Any, label: str, maximum: int, *, required: bool = False) -> str:
        if not isinstance(value, str):
            raise ValueError(f"{label} 必须是字符串")
        result = value.strip()
        if len(result) > maximum or (required and not result):
            raise ValueError(f"{label} 长度必须为 {1 if required else 0}-{maximum} 个字符")
        return result

    @classmethod
    def normalize(cls, raw: Any) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise ValueError("habits 必须是对象")
        wake_name = cls._clean_string(raw.get("wakeName", raw.get("wake_name", "")), "wakeName", 40)
        routines = raw.get("routines", [])
        if not isinstance(routines, list) or len(routines) > cls.MAX_ROUTINES:
            raise ValueError(f"routines 必须是最多 {cls.MAX_ROUTINES} 项的数组")
        normalized: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for index, routine in enumerate(routines):
            if not isinstance(routine, dict):
                raise ValueError(f"routines[{index}] 必须是对象")
            routine_id = cls._clean_string(routine.get("id") or uuid.uuid4().hex, f"routines[{index}].id", 80, required=True)
            if not re.fullmatch(r"[A-Za-z0-9._:-]{1,80}", routine_id):
                raise ValueError(f"routines[{index}].id 只能包含字母、数字和 . _ : -")
            if routine_id in seen_ids:
                raise ValueError("习惯场景 id 不能重复")
            seen_ids.add(routine_id)
            name = cls._clean_string(routine.get("name", ""), f"routines[{index}].name", 80, required=True)
            clean_lists: dict[str, list[str]] = {}
            for field in ("triggers", "items"):
                values = routine.get(field, [])
                if not isinstance(values, list) or len(values) > cls.MAX_LIST_ITEMS:
                    raise ValueError(f"routines[{index}].{field} 必须是最多 {cls.MAX_LIST_ITEMS} 项的数组")
                cleaned = []
                for value in values:
                    text = cls._clean_string(value, f"routines[{index}].{field}", cls.MAX_TEXT, required=True)
                    if text not in cleaned:
                        cleaned.append(text)
                clean_lists[field] = cleaned
            if not clean_lists["triggers"] or not clean_lists["items"]:
                raise ValueError("每个习惯场景至少要有一个触发说法和一个物品")
            try:
                use_count = max(0, int(routine.get("useCount", routine.get("use_count", 0))))
            except (TypeError, ValueError):
                use_count = 0
            last_used = routine.get("lastUsedAt", routine.get("last_used_at", ""))
            if not isinstance(last_used, str):
                last_used = ""
            normalized.append({
                "id": routine_id,
                "name": name,
                "triggers": clean_lists["triggers"],
                "items": clean_lists["items"],
                "useCount": use_count,
                "lastUsedAt": last_used[:40],
            })
        return {"wakeName": wake_name, "routines": normalized}

    def _load(self) -> None:
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                return
            self.data = self.normalize(saved.get("habits", {}))
            self.revision = max(0, int(saved.get("revision", 0)))
            receipts = saved.get("receipts", {})
            if isinstance(receipts, dict):
                self.receipts = {str(key): value for key, value in receipts.items()
                                 if isinstance(key, str) and isinstance(value, dict)}
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError):
            self.data = {"wakeName": "", "routines": []}
            self.revision = 0
            self.receipts = {}

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"revision": self.revision, "habits": self.data, "receipts": self.receipts},
                             ensure_ascii=False, indent=2)
        fd, temp_name = tempfile.mkstemp(prefix="habit-memory-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self.path)
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass

    def get(self) -> dict[str, Any]:
        with self.lock:
            return {"revision": self.revision,
                    "habits": json.loads(json.dumps(self.data, ensure_ascii=False))}

    def replace(self, raw: Any, *, expected_revision: int | None = None,
                event_id: str | None = None) -> dict[str, Any]:
        normalized = self.normalize(raw)
        canonical = json.dumps({"habits": normalized, "expected_revision": expected_revision},
                               ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        with self.lock:
            if event_id:
                receipt = self.receipts.get(event_id)
                if receipt:
                    if receipt.get("fingerprint") != fingerprint:
                        raise HabitConflictError("event_id 已用于不同内容", current_revision=self.revision, current=self.get())
                    return {"revision": int(receipt.get("revision", self.revision)), "duplicate": True,
                            "habits": json.loads(json.dumps(self.data, ensure_ascii=False))}
            if expected_revision is not None and expected_revision != self.revision:
                raise HabitConflictError("revision_conflict", current_revision=self.revision, current=self.get())
            previous_by_id = {item["id"]: item for item in self.data.get("routines", [])}
            for routine in normalized["routines"]:
                previous = previous_by_id.get(routine["id"], {})
                routine["useCount"] = max(routine["useCount"], int(previous.get("useCount", 0)))
                routine["lastUsedAt"] = routine["lastUsedAt"] or str(previous.get("lastUsedAt", ""))
            self.data = normalized
            self.revision += 1
            if event_id:
                self.receipts[event_id] = {"fingerprint": fingerprint, "revision": self.revision}
                if len(self.receipts) > self.MAX_RECEIPTS:
                    self.receipts = dict(list(self.receipts.items())[-self.MAX_RECEIPTS:])
            self._write()
            return {"revision": self.revision, "duplicate": False,
                    "habits": json.loads(json.dumps(self.data, ensure_ascii=False))}

    def match(self, text: str) -> dict[str, Any] | None:
        normalized_text = self._normalize_text(text)
        if not normalized_text:
            return None
        # A denial or an unresolved question may show no scene at all. Neither can
        # become an opening request; opening always needs the separate confirm API.
        suppress = ("不出门", "不要出门", "别出门", "不想出门", "先不出门", "取消出门",
                    "不去了", "不去公司", "不要开门", "别开门", "先别开", "不要打开",
                    "吗", "是不是", "要不要", "能不能", "可不可以", "是否", "怎么办")
        if any(term in normalized_text for term in suppress):
            return None
        with self.lock:
            routines = self.data.get("routines", [])
            scored = []
            for routine in routines:
                matches = [self._normalize_text(trigger) for trigger in routine["triggers"]
                           if self._normalize_text(trigger) and self._normalize_text(trigger) in normalized_text]
                score = max((len(trigger) for trigger in matches), default=0)
                if score:
                    scored.append((score, routine))
            if scored:
                best_score = max(score for score, _ in scored)
                winners = [routine for score, routine in scored if score == best_score]
                if len({routine["id"] for routine in winners}) != 1:
                    return None
                routine = winners[0]
            else:
                wake_name = self._normalize_text(self.data.get("wakeName", ""))
                routine = None
                if wake_name and f"小{wake_name}" in normalized_text and routines:
                    routine = max(routines, key=lambda item: int(item.get("useCount", 0)))
            if routine is None:
                return None
            routine["useCount"] = int(routine.get("useCount", 0)) + 1
            routine["lastUsedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._write()  # Usage statistics do not change the configuration revision.
            return json.loads(json.dumps(routine, ensure_ascii=False))
