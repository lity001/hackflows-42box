"""摄像头抓拍与可选的 MAP MiniCPM-V 视觉识别。

默认 VISION_MODE=mock，方便没有摄像头或 API 密钥时演示网页流程。
设置 VISION_MODE=api 后，需要配置 MAP_API_KEY、可选 MAP_BASE_URL 和 VISION_MODEL；旧的 OPENBMB_* 环境变量仍兼容。
"""
from __future__ import annotations

import base64
import json
import os
from typing import Any


class VisionClient:
    def __init__(self) -> None:
        self.mode = os.getenv("VISION_MODE", "mock").lower()
        self.model = os.getenv("VISION_MODEL", "MiniCPM-V-4.7-1B")
        self.base_url = os.getenv("MAP_BASE_URL", os.getenv("OPENBMB_BASE_URL", "https://api.modelbest.cn/v1"))
        self.api_key = os.getenv("MAP_API_KEY", os.getenv("OPENBMB_API_KEY", ""))

    def capture_jpeg(self, camera_index: int = 0) -> bytes:
        try:
            import cv2
        except ImportError as exc:
            raise RuntimeError("摄像头功能需要安装 opencv-python；文字和模拟模式不受影响") from exc
        camera = cv2.VideoCapture(camera_index)
        try:
            ok, frame = camera.read()
        finally:
            camera.release()
        if not ok:
            raise RuntimeError("摄像头抓拍失败，请检查摄像头权限或 camera_index")
        ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not ok:
            raise RuntimeError("摄像头图像编码失败")
        return encoded.tobytes()

    def identify(self, image: bytes | None = None) -> dict[str, Any]:
        if self.mode != "api":
            return {
                "item": "苹果",
                "category": "水果",
                "desc": "模拟识别：中等大小的红色苹果",
                "mode": "mock",
                "is_food": True,
                "portion_grams_min": 130,
                "portion_grams_max": 190,
                "kcal_per_100g_min": 45,
                "kcal_per_100g_max": 60,
                "confidence": 0.72,
            }
        if not self.api_key:
            raise RuntimeError("VISION_MODE=api 时必须设置 MAP_API_KEY 或 OPENBMB_API_KEY")
        if not image:
            image = self.capture_jpeg()
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError("视觉 API 模式需要安装 openai") from exc
        prompt = (
            "你是智能储物柜的视觉识别引擎。识别图片中的物品，严格只输出 JSON，格式为 "
            '{\"item\":\"物品名称\",\"category\":\"类别\",\"desc\":\"颜色与外观简述\"}'
        )
        client = OpenAI(api_key=self.api_key, base_url=self.base_url, timeout=8.0)
        response = client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")}},
            ]}],
            temperature=0.1,
        )
        raw = response.choices[0].message.content.strip()
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.startswith("json"):
                raw = raw[4:].lstrip()
        result = json.loads(raw)
        normalized = {
            "item": str(result.get("item", "随身物品")),
            "category": str(result.get("category", "通用")),
            "desc": str(result.get("desc", "")),
            "mode": "api",
            "is_food": bool(result.get("is_food", False)),
        }
        if normalized["is_food"]:
            for key in ("portion_grams_min", "portion_grams_max", "kcal_per_100g_min", "kcal_per_100g_max", "confidence"):
                try:
                    value = float(result.get(key))
                    normalized[key] = value if value >= 0 else None
                except (TypeError, ValueError):
                    normalized[key] = None
        return normalized


vision = VisionClient()
