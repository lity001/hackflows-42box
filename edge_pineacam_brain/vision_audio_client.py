import base64
import json
import cv2
from openai import OpenAI

API_KEY = "YOUR_OPENBMB_API_KEY"
BASE_URL = "https://api.openbmb.cn/v1"
VISION_MODEL = "MiniCPM-V"

class MultimodalClient:
    def __init__(self, mock_mode=True):
        self.mock_mode = mock_mode
        if not self.mock_mode:
            self.client = OpenAI(api_key=API_KEY, base_url=BASE_URL, timeout=3.5)

    def capture_image_base64(self, cam_index=0) -> str:
        cap = cv2.VideoCapture(cam_index)
        ret, frame = cap.read()
        cap.release()
        if not ret:
            raise RuntimeError("摄像头抓拍失败，请检查 /dev/video0")
        _, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return base64.b64encode(buffer).decode("utf-8")

    def identify_item(self, image_b64: str = "") -> dict:
        if self.mock_mode:
            return {"item": "黑色快充充电宝", "category": "数码配件", "desc": "长方形黑色外壳带电量数显"}

        prompt = (
            "你是一个智能储物柜的视觉识别引擎。请识别图中用户手持的物品（若有文字或药盒标签请提取关键名称），"
            "严格只输出纯 JSON，不要任何 Markdown 标记，格式如下："
            '{"item": "物品名称", "category": "电子/钥匙/药品/日用", "desc": "颜色与外观简述"}'
        )
        try:
            resp = self.client.chat.completions.create(
                model=VISION_MODEL,
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}}
                    ]
                }],
                temperature=0.1
            )
            raw = resp.choices[0].message.content.strip().strip("```json").strip("```")
            return json.loads(raw)
        except Exception as e:
            print(f"[视觉API超时/异常，启用本地兜底] {e}")
            return {"item": "随身物品", "category": "通用", "desc": "离线快速存入"}

    def speak(self, text: str):
        print(f"[PineaCam 语音播报]: {text}")
