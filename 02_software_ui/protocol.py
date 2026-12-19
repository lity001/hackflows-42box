"""柜门串口协议工具。

`pinea-7byte-v1` 是带 QUERY/STATUS 的候选协议；队友提供的 ESP-IDF 6.1
固件使用同样的 7 字节帧，但控制应答类型是 `0xAA`，且当前没有 QUERY/STATUS。
"""
from dataclasses import dataclass

HEADER = b"\xfe\xef"
CONTROL, QUERY, ACK, STATUS = 0x01, 0x02, 0x81, 0x82
ESP32_ACK = 0xAA
KEEP = 0xFF
LED_OFF, LED_ON = 0x00, 0x01
SLOT_MIN, SLOT_MAX = 1, 4
FRAME_SIZE = 7
PINEA_PROTOCOL = "pinea-7byte-v1"
ESP32_IDF61_PROTOCOL = "esp32-idf61-control-aa-v1"


def crc8(data: bytes) -> int:
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = ((value << 1) ^ 0x07) & 0xFF if value & 0x80 else (value << 1) & 0xFF
    return value


def build_frame(kind: int, slot: int, door: int, lamp: int) -> bytes:
    if slot not in range(SLOT_MIN, SLOT_MAX + 1):
        raise ValueError("柜号应为 1 到 4")
    payload = bytes((kind, slot, door, lamp))
    return HEADER + payload + bytes((crc8(payload),))


@dataclass(frozen=True)
class Frame:
    kind: int
    slot: int
    door: int
    lamp: int


def parse_frame(packet: bytes) -> Frame:
    if len(packet) != FRAME_SIZE or packet[:2] != HEADER or crc8(packet[2:6]) != packet[6]:
        raise ValueError("帧头、长度或 CRC 错误")
    kind, slot, door, lamp = packet[2:6]
    if slot not in range(SLOT_MIN, SLOT_MAX + 1):
        raise ValueError("回包柜号应为 1 到 4")
    if kind not in (ACK, STATUS, ESP32_ACK):
        raise ValueError(f"不支持的回包类型 0x{kind:02X}")
    if kind == STATUS and (door not in (0, 1, KEEP) or lamp not in (0, 1, KEEP)):
        raise ValueError("STATUS 回包含无效字段")
    return Frame(kind, slot, door, lamp)


def validate_reply(packet: bytes, *, expected_kind: int, slot: int, request: bytes | None = None) -> Frame:
    reply = parse_frame(packet)
    if reply.kind != expected_kind or reply.slot != slot:
        raise ValueError("回复类型或柜号与请求不符")
    if expected_kind in (ACK, ESP32_ACK) and request is not None and packet[4:6] != request[4:6]:
        raise ValueError("ACK 回包与发出的控制指令不一致")
    return reply
