"""PineaCam 主机和 ESP32 在同一进程内通过原始字节收发。"""
from dataclasses import dataclass
import json
import re
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

CONTROL, QUERY, ACK, STATUS = 0x01, 0x02, 0x81, 0x82
KEEP = 0xff


def crc8(data):
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = ((value << 1) ^ (7 if value & 0x80 else 0)) & 0xff
    return value


def frame(kind, box, door, light):
    payload = bytes([kind, box, door, light])
    return b'\xfe\xef' + payload + bytes([crc8(payload)])


def unpack(packet):
    if len(packet) != 7 or packet[:2] != b'\xfe\xef' or crc8(packet[2:6]) != packet[6]:
        raise ValueError("帧头、长度或 CRC 错误")
    kind, box, door, light = packet[2:6]
    if box not in range(1, 5):
        raise ValueError("柜号应为 1 到 4")
    return kind, box, door, light


class VirtualBoard:
    def __init__(self):
        self.doors = [False] * 4
        self.lights = [False] * 4
        self.moves = 0

    def receive(self, packet):
        kind, box, door, light = unpack(packet)
        index = box - 1
        if kind == QUERY:
            if door or light:
                raise ValueError("查询帧占位字段应为 00 00")
            return frame(STATUS, box, self.doors[index], self.lights[index])
        if kind != CONTROL or door not in (0, 1, KEEP) or light not in (0, 1, KEEP):
            raise ValueError("不支持的控制帧")
        if door != KEEP and self.doors[index] != bool(door):
            self.doors[index] = bool(door)
            self.moves += 1
        if light != KEEP:
            self.lights[index] = bool(light)
        return frame(ACK, box, door, light)


class PineaCam:
    def __init__(self, exchange):
        self.exchange = exchange

    def run(self, action, box):
        if action not in ("query", "open", "close") or type(box) is not int or box not in range(1, 5):
            raise ValueError("需要先确认动作和柜号")
        trace = []
        def send(request, expected_kind):
            reply = self.exchange(request)
            kind, reply_box, door, light = unpack(reply)
            if kind != expected_kind or reply_box != box:
                raise ValueError("回复类型或柜号与请求不符")
            if kind == ACK and reply[4:6] != request[4:6]:
                raise ValueError("控制回包与发出的指令不一致")
            if kind == STATUS and (door not in (0, 1, KEEP) or light not in (0, 1, KEEP)):
                raise ValueError("状态回复含无效字段")
            trace.extend([("发送", request), ("收到", reply)])
            return door
        if action != "query":
            send(frame(CONTROL, box, int(action == "open"), KEEP), ACK)
        door = send(frame(QUERY, box, 0, 0), STATUS)
        return door, trace


TRANSLATION = str.maketrans("一二两三四號門開嗎關著", "12234号门开吗关着")
SLOT = r"(?:第)?([1-4])(?:号(?:柜门|门|格子?|柜)|扇门|格)"
PREFIX = r"(?:请|麻烦)?(?:帮我|给我)?"
QUERY_PREFIX = r"(?:请问|我想问一下|我想知道|帮我看看|看一下|查一下|查询|看看)?"
def interpret_local(sentence):
    s = re.sub(r"[\s，,。.!！、]", "", unicodedata.normalize("NFKC", sentence)).translate(TRANSLATION)
    # 只执行范围明确的整句。没有格号或一段话出现相互冲突的意思时，请用户确认。
    queries = [
        QUERY_PREFIX + SLOT + r"(?:现在)?(?:是)?(?:开着|关着|打开了|关好了|关闭了|开了|关了|锁上了)(?:的)?(?:吗|么|嘛|没有|没|[?？])",
        QUERY_PREFIX + SLOT + r"(?:现在)?(?:是开着还是关着|是开是关|开没开|关没关|有没有打开|有没有关好|什么状态)",
        QUERY_PREFIX + SLOT + r"(?:的)?(?:状态|开关状态)",
    ]
    for pattern in queries:
        m = re.fullmatch(pattern + r"[?？]?", s)
        if m:
            return "query", int(m[1])
    for action, verb in (("open", r"(?:打开|开启|开一下)"), ("close", r"(?:关上|关好|关闭|关一下)")):
        for pattern in [PREFIX + r"(?:把|将)" + SLOT + verb, PREFIX + verb + SLOT]:
            m = re.fullmatch(pattern + r"(?:吧|一下)?", s)
            if m:
                return action, int(m[1])
    return "clarify", None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True, repr=False)
class Model:
    base: str
    name: str
    key: str

    def __post_init__(self):
        parts = urlsplit(self.base)
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment or not self.name.strip()):
            raise ValueError("请填写提供方的 HTTPS 地址和模型名称。")

    def interpret(self, text):
        instruction = ("你是四格储物柜的意图解析器。只输出JSON对象，格式为"
                       '{"action":"query或open或close或clarify","box":1到4或null}。'
                       "询问一扇门是否开着、关没关、是不是已经打开，都只查询。明确要求开或关才控制。"
                       "否定、假设、闲聊、对象或格号不清、多个可能动作，应追问。不得猜测格号。"
                       "原话包含先别开、只想知道时只执行清晰的查询。")
        base = self.base.rstrip("/")
        url = base if base.endswith("/chat/completions") else base + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        data = {"model": self.name, "messages": [{"role":"system","content":instruction}, {"role":"user","content":text}]}
        try:
            req = Request(url, json.dumps(data).encode("utf-8"), headers)
            with build_opener(NoRedirect).open(req, timeout=30) as response:
                reply = json.load(response)["choices"][0]["message"]["content"].strip()
            if reply.startswith(chr(96)*3) and reply.endswith(chr(96)*3):
                reply = reply.partition("\n")[2][:-3]
            result = json.loads(reply)
            action, box = result["action"], result["box"]
            if action in ("query","open","close") and type(box) is int and 1 <= box <= 4:
                return action, box
            return "clarify", None
        except HTTPError as e:
            raise ValueError(f"模型接口返回 {e.code}，请核对接口设置。") from None
        except (URLError, OSError):
            raise ValueError("暂时连不上模型接口。可切换到离线模式。") from None
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            raise ValueError("模型回复格式有误，本次未发柜门指令。") from None
