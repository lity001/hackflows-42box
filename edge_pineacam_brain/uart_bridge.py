import serial
import time

SERIAL_PORT = "/dev/ttyS1"
BAUD_RATE = 115200

class UartBridge:
    def __init__(self, mock_mode=True):
        self.mock_mode = mock_mode
        self.ser = None
        if not self.mock_mode:
            self.ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=0.5)

    def send_box_cmd(self, box_id: int, is_open: bool, color: int = 1, blink: bool = False):
        state_byte = 0x01 if is_open else 0x00
        blink_byte = 0x01 if blink else 0x00
        payload = [0x04, box_id & 0xFF, state_byte, color & 0xFF, blink_byte]
        checksum = sum(payload) & 0xFF
        frame = bytes([0xFE, 0xEF] + payload + [checksum])

        if self.mock_mode:
            hex_str = " ".join(f"{b:02X}" for b in frame)
            action_txt = "弹开柜门" if is_open else "关闭锁定"
            print(f"[模拟UART发送] -> {box_id}号格 | {action_txt} | 灯色:{color} | 帧数据: {hex_str}")
        else:
            self.ser.write(frame)
            self.ser.flush()
