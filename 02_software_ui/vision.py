"""摄像头抓拍与可选的 MiniCPM-V 视觉识别。

默认 VISION_MODE=mock，方便没有摄像头或 API 密钥时演示网页流程。
设置 VISION_MODE=api 后，需要配置 OPENBMB_API_KEY、可选 OPENBMB_BASE_URL 和 VISION_MODEL。
"""
from __future__ import annotations

import base64
import json
import os
from typing import Any


class VisionClient:
    def __init__(self) -> None:
        self.mode = os.getenv("VISION_MODE", "mock").lower()
        self.model = os.getenv("VISION_MODEL", "MiniCPM-V")
        self.base_url = os.getenv("OPENBMB_BASE_URL", "https://api.openbmb.cn/v1")
        self.api_key = os.getenv("OPENBMB_API_KEY", "")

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
            return {"item": "黑色快充充电宝", "category": "数码配件", "desc": "模拟识别：长方形黑色外壳带电量数显", "mode": "mock"}
        if not self.api_key:
            raise RuntimeError("VISION_MODE=api 时必须设置 OPENBMB_API_KEY")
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
        return {"item": str(result.get("item", "随身物品")), "category": str(result.get("category", "通用")), "desc": str(result.get("desc", "")), "mode": "api"}


vision = VisionClient()
