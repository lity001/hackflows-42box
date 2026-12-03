import json
from openai import OpenAI
from memory_store import LockerMemory
from uart_bridge import UartBridge
from vision_audio_client import MultimodalClient, API_KEY, BASE_URL

MOCK_MODE = True

class SmartLockerAgent:
    def __init__(self):
        self.memory = LockerMemory()
        self.uart = UartBridge(mock_mode=MOCK_MODE)
        self.mm = MultimodalClient(mock_mode=MOCK_MODE)
        if not MOCK_MODE:
            self.llm = OpenAI(api_key=API_KEY, base_url=BASE_URL, timeout=4.0)

    def handle_proximity_store(self):
        print("\n--- 触发靠近存入流程 ---")
        img_b64 = "" if MOCK_MODE else self.mm.capture_image_base64()
        info = self.mm.identify_item(img_b64)

        box_id = self.memory.allocate_empty_box()
        if box_id == -1:
            self.mm.speak("储物柜已满，请先取出部分物品。")
            return

        self.memory.store_item(box_id, info["item"], info["category"], info["desc"])
        self.uart.send_box_cmd(box_id=box_id, is_open=True, color=2, blink=False)
        self.mm.speak(f"已识别{info['item']}，为您打开{box_id}号格，请放入。")

    def handle_voice_query(self, user_speech: str):
        print(f"\n--- 触发语音寻物：'{user_speech}' ---")
        status_text = self.memory.get_status_summary()

        if MOCK_MODE:
            for line in status_text.split("\n"):
                if "充电宝" in line or "出差" in user_speech:
                    target_box = int(line[0])
                    item_name = self.memory.retrieve_item(target_box)
                    self.uart.send_box_cmd(box_id=target_box, is_open=True, color=4, blink=True)
                    self.mm.speak(f"已为您找到{item_name}，在{target_box}号格，柜门已打开。")
                    return
            self.mm.speak("未在柜内找到相关物品。")
            return

        tools = [{
            "type": "function",
            "function": {
                "name": "open_target_box",
                "description": "根据用户寻找的物品，打开对应的储物柜格子并取出记录",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "box_id": {"type": "integer", "description": "目标格号 1 到 4"},
                        "reply": {"type": "string", "description": "不超过15字的简短语音提示"}
                    },
                    "required": ["box_id", "reply"]
                }
            }
        }]

        sys_prompt = f"你是智能储物柜AI管家。当前柜内实时状态如下：\n{status_text}\n请根据用户的话判断要找哪一格的物品并调用 open_target_box 工具；若柜内没有，直接简短回答没有找到。"
        try:
            resp = self.llm.chat.completions.create(
                model="MiniCPM-V",
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_speech}
                ],
                tools=tools
            )
            msg = resp.choices[0].message
            if msg.tool_calls:
                args = json.loads(msg.tool_calls[0].function.arguments)
                bid = args["box_id"]
                self.memory.retrieve_item(bid)
                self.uart.send_box_cmd(box_id=bid, is_open=True, color=4, blink=True)
                self.mm.speak(args["reply"])
            else:
                self.mm.speak(msg.content)
        except Exception as e:
            print(f"[Agent调用异常] {e}")
            self.mm.speak("网络波动，请稍后再试。")

if __name__ == "__main__":
    agent = SmartLockerAgent()
    agent.handle_proximity_store()
    print("\n当前记忆库状态：\n" + agent.memory.get_status_summary())
    agent.handle_voice_query("我明天出差要用的东西放第几格了？")
