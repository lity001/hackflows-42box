import json
import os
from datetime import datetime

MEMORY_FILE = "locker_memory.json"
TOTAL_BOXES = 4

class LockerMemory:
    def __init__(self, filepath=MEMORY_FILE):
        self.filepath = filepath
        if not os.path.exists(self.filepath):
            self._init_empty_boxes()

    def _init_empty_boxes(self):
        data = {
            str(i): {"box_id": i, "occupied": False, "item": "", "category": "", "desc": "", "updated_at": ""}
            for i in range(1, TOTAL_BOXES + 1)
        }
        self._save(data)

    def _load(self) -> dict:
        with open(self.filepath, "r", encoding="utf-8") as f:
            return json.load(f)

    def _save(self, data: dict):
        with open(self.filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def allocate_empty_box(self) -> int:
        data = self._load()
        for i in range(1, TOTAL_BOXES + 1):
            if not data[str(i)]["occupied"]:
                return i
        return -1

    def store_item(self, box_id: int, item: str, category: str = "通用", desc: str = ""):
        data = self._load()
        data[str(box_id)] = {
            "box_id": box_id,
            "occupied": True,
            "item": item,
            "category": category,
            "desc": desc,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        self._save(data)

    def retrieve_item(self, box_id: int):
        data = self._load()
        item_name = data[str(box_id)]["item"]
        data[str(box_id)] = {
            "box_id": box_id,
            "occupied": False,
            "item": "",
            "category": "",
            "desc": "",
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        self._save(data)
        return item_name

    def get_status_summary(self) -> str:
        data = self._load()
        lines = []
        for i in range(1, TOTAL_BOXES + 1):
            box = data[str(i)]
            if box["occupied"]:
                lines.append(f"{i}号格：已存放【{box['item']}】（类别：{box['category']}，特征：{box['desc']}，存入时间：{box['updated_at']}）")
            else:
                lines.append(f"{i}号格：空闲")
        return "\n".join(lines)
