#!/usr/bin/env python3
"""Send cabinet inventory events to the ESP32 over a MaixCAM UART."""

from __future__ import annotations

import json
import os
import signal
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from cabinet_bridge import (
    mark_serial_event_delivered,
    mark_serial_event_failed,
    next_serial_event,
)


SERIAL_DEVICE = os.environ.get("CABINET_SERIAL_DEVICE", "/dev/ttyS2")
BAUDRATE = int(os.environ.get("CABINET_SERIAL_BAUD", "115200"))
WRITE_TIMEOUT = float(os.environ.get("CABINET_SERIAL_WRITE_TIMEOUT", "2"))
WRITE_RETRY_DELAY = float(os.environ.get("CABINET_SERIAL_WRITE_RETRY_DELAY", "0.01"))
FRAME_INTERVAL_SECONDS = float(os.environ.get("CABINET_SERIAL_FRAME_INTERVAL", "1"))
CABINET_SERVER_URL = os.environ.get("CABINET_SERVER_URL", "").rstrip("/")
HEADER = b"\xFE\xEF"
CONTROL_COMMAND = 0x01
REPLY_COMMAND = 0xAA
OPEN_DOOR = 0x01
CLOSE_DOOR = 0x00
LED_ON = 0x01
LED_OFF = 0x00
REPLY_TIMEOUT_MS = int(os.environ.get("CABINET_SERIAL_REPLY_TIMEOUT_MS", "200"))
REQUIRE_REPLY = os.environ.get("CABINET_SERIAL_REQUIRE_REPLY", "1") != "0"


def next_remote_serial_event() -> tuple[int, str] | None:
    request = Request(urljoin(CABINET_SERVER_URL + "/", "serial/next"))
    try:
        response = urlopen(request, timeout=5)
    except HTTPError as exc:
        if exc.code == 204:
            return None
        raise

    with response:
        if response.status == 204:
            return None
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("server returned an invalid serial event")
    event_id = data.get("id")
    payload = data.get("payload")
    if isinstance(event_id, bool) or not isinstance(event_id, int) or event_id <= 0:
        raise ValueError("server returned an invalid serial event id")
    if not isinstance(payload, str):
        raise ValueError("server returned an invalid serial event payload")
    return event_id, payload


def acknowledge_remote_serial_event(event_id: int, reply: bytes | None) -> None:
    body = json.dumps(
        {
            "id": event_id,
            "reply_hex": reply.hex(" ").upper() if reply else None,
        }
    ).encode("utf-8")
    request = Request(
        urljoin(CABINET_SERVER_URL + "/", "serial/ack"),
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=5) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise ValueError("server did not acknowledge the serial event")


def fail_remote_serial_event(event_id: int, reason: str) -> None:
    body = json.dumps({"id": event_id, "error": reason}).encode("utf-8")
    request = Request(
        urljoin(CABINET_SERVER_URL + "/", "serial/fail"),
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=5) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise ValueError("server did not record the serial failure")


def crc8(data: bytes) -> int:
    """CRC-8 with polynomial 0x07, init 0, no reflection or xorout."""
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = ((value << 1) ^ 0x07) & 0xFF if value & 0x80 else (value << 1) & 0xFF
    return value


def control_frame(box: int, motor: int = OPEN_DOOR, led: int = LED_ON) -> bytes:
    if not 1 <= box <= 4:
        raise ValueError("box must be between 1 and 4 for the ESP32 protocol")
    if motor not in (OPEN_DOOR, CLOSE_DOOR):
        raise ValueError("motor must be 0 (close) or 1 (open)")
    if led not in (LED_OFF, LED_ON):
        raise ValueError("led must be 0 (off) or 1 (on)")
    body = bytes((CONTROL_COMMAND, box, motor, led))
    return HEADER + body + bytes((crc8(body),))


def reply_frame(box: int, motor: int, led: int) -> bytes:
    """Build the ESP32 acknowledgement frame shown in the protocol table."""
    if not 1 <= box <= 4:
        raise ValueError("box must be between 1 and 4 for the ESP32 protocol")
    if motor not in (OPEN_DOOR, CLOSE_DOOR):
        raise ValueError("motor must be 0 (close) or 1 (open)")
    if led not in (LED_OFF, LED_ON):
        raise ValueError("led must be 0 (off) or 1 (on)")
    body = bytes((REPLY_COMMAND, box, motor, led))
    return HEADER + body + bytes((crc8(body),))


def event_frame(payload: str) -> tuple[bytes, dict[str, Any]]:
    event = json.loads(payload)
    if not isinstance(event, dict):
        raise ValueError("serial event must be a JSON object")
    box = event.get("box")
    if isinstance(box, bool) or not isinstance(box, int):
        raise ValueError("serial event box must be an integer")
    action = event.get("action", "open_door")
    if action == "close_door":
        motor, led = CLOSE_DOOR, LED_OFF
    elif action in ("open_door", None):
        motor, led = OPEN_DOOR, LED_ON
    else:
        raise ValueError(f"unsupported serial event action: {action}")
    event["action"] = "close_door" if action == "close_door" else "open_door"
    return control_frame(box, motor, led), event


def read_reply(serial_dev, expected: bytes) -> bytes | None:
    """Read and validate one optional seven-byte acknowledgement frame."""
    if REPLY_TIMEOUT_MS <= 0:
        return None
    read = getattr(serial_dev, "read", None)
    if read is None:
        return None
    try:
        received = read(timeout=REPLY_TIMEOUT_MS)
    except (TypeError, IOError, OSError) as exc:
        print(f"[cabinet-serial] UART reply read failed: {exc}", flush=True)
        return None
    if not received:
        return None
    if not isinstance(received, (bytes, bytearray)):
        print(
            f"[cabinet-serial] UART reply has unexpected type "
            f"{type(received).__name__}",
            flush=True,
        )
        return None
    received = bytes(received)
    if received != expected:
        print(
            f"[cabinet-serial] UART reply mismatch: "
            f"{received.hex(' ').upper()} expected={expected.hex(' ').upper()}",
            flush=True,
        )
        return None
    print(f"[cabinet-serial] UART reply: {received.hex(' ').upper()}", flush=True)
    return received


def open_uart():
    from maix import err, pinmap, uart

    if SERIAL_DEVICE == "/dev/ttyS4":
        pin_function = {"A21": "UART4_TX", "A22": "UART4_RX"}
    elif SERIAL_DEVICE == "/dev/ttyS2":
        pin_function = {"B0": "UART2_TX", "B1": "UART2_RX"}
    else:
        pin_function = {}

    for pin, function in pin_function.items():
        err.check_raise(
            pinmap.set_pin_function(pin, function),
            f"Failed to set {pin} to {function}",
        )

    return uart.UART(SERIAL_DEVICE, BAUDRATE)


def close_uart(serial_dev) -> None:
    close = getattr(serial_dev, "close", None)
    if close is not None:
        close()


def write_frame(serial_dev, frame: bytes) -> int:
    """Write the complete binary frame or raise without acknowledging it."""
    deadline = time.monotonic() + max(0.1, WRITE_TIMEOUT)
    offset = 0
    while offset < len(frame):
        written = serial_dev.write(frame[offset:])
        if not isinstance(written, int):
            raise IOError(f"UART write returned {type(written).__name__}, expected int")
        if written < 0:
            raise IOError(f"UART write failed with error {-written}")
        if written == 0:
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"UART write timed out at {offset}/{len(frame)} bytes"
                )
            time.sleep(max(0.001, WRITE_RETRY_DELAY))
            continue
        offset += written
    return offset


def run() -> None:
    expected_frames = {
        (1, OPEN_DOOR, LED_ON): "FE EF 01 01 01 01 6F",
        (1, CLOSE_DOOR, LED_OFF): "FE EF 01 01 00 00 7D",
        (2, OPEN_DOOR, LED_ON): "FE EF 01 02 01 01 D2",
        (2, CLOSE_DOOR, LED_OFF): "FE EF 01 02 00 00 C0",
        (3, OPEN_DOOR, LED_ON): "FE EF 01 03 01 01 B9",
        (3, CLOSE_DOOR, LED_OFF): "FE EF 01 03 00 00 AB",
        (4, OPEN_DOOR, LED_ON): "FE EF 01 04 01 01 AF",
        (4, CLOSE_DOOR, LED_OFF): "FE EF 01 04 00 00 BD",
    }
    for (box, motor, led), expected in expected_frames.items():
        if control_frame(box, motor, led).hex(" ").upper() != expected:
            raise RuntimeError(
                f"CRC-8 implementation does not match protocol frame: {expected}"
            )

    expected_replies = {
        (1, OPEN_DOOR, LED_ON): "FE EF AA 01 01 01 1A",
        (1, CLOSE_DOOR, LED_OFF): "FE EF AA 01 00 00 08",
        (2, OPEN_DOOR, LED_ON): "FE EF AA 02 01 01 A7",
        (2, CLOSE_DOOR, LED_OFF): "FE EF AA 02 00 00 B5",
        (3, OPEN_DOOR, LED_ON): "FE EF AA 03 01 01 CC",
        (3, CLOSE_DOOR, LED_OFF): "FE EF AA 03 00 00 DE",
        (4, OPEN_DOOR, LED_ON): "FE EF AA 04 01 01 DA",
        (4, CLOSE_DOOR, LED_OFF): "FE EF AA 04 00 00 C8",
    }
    for (box, motor, led), expected in expected_replies.items():
        if reply_frame(box, motor, led).hex(" ").upper() != expected:
            raise RuntimeError(
                f"CRC-8 implementation does not match protocol reply: {expected}"
            )

    serial_dev = open_uart()
    print(
        f"[cabinet-serial] UART ready: {SERIAL_DEVICE} {BAUDRATE} 8N1",
        flush=True,
    )
    try:
        sent_event_waiting_for_ack: tuple[int, bytes | None] | None = None
        failed_event_waiting_for_ack: tuple[int, str] | None = None
        last_frame_completed_at: float | None = None
        while True:
            if sent_event_waiting_for_ack is not None:
                try:
                    event_id, reply = sent_event_waiting_for_ack
                    acknowledge_remote_serial_event(event_id, reply)
                    print(
                        f"[cabinet-serial] acknowledged event "
                        f"{event_id} reply={reply.hex(' ').upper() if reply else 'none'}",
                        flush=True,
                    )
                    sent_event_waiting_for_ack = None
                except (URLError, TimeoutError, ValueError) as exc:
                    print(
                        f"[cabinet-serial] server acknowledgement failed: {exc}",
                        flush=True,
                    )
                    time.sleep(1)
                continue

            if failed_event_waiting_for_ack is not None:
                try:
                    event_id, reason = failed_event_waiting_for_ack
                    fail_remote_serial_event(event_id, reason)
                    print(
                        f"[cabinet-serial] marked event {event_id} failed: {reason}",
                        flush=True,
                    )
                    failed_event_waiting_for_ack = None
                except (URLError, TimeoutError, ValueError) as exc:
                    print(
                        f"[cabinet-serial] server failure update failed: {exc}",
                        flush=True,
                    )
                    time.sleep(1)
                continue

            try:
                pending = (
                    next_remote_serial_event()
                    if CABINET_SERVER_URL
                    else next_serial_event()
                )
            except (URLError, TimeoutError, ValueError) as exc:
                print(f"[cabinet-serial] server poll failed: {exc}", flush=True)
                time.sleep(1)
                continue
            if pending is None:
                time.sleep(0.25)
                continue

            event_id, payload = pending
            frame, event = event_frame(payload)
            if last_frame_completed_at is not None:
                remaining = FRAME_INTERVAL_SECONDS - (
                    time.monotonic() - last_frame_completed_at
                )
                if remaining > 0:
                    time.sleep(remaining)
            written = write_frame(serial_dev, frame)
            last_frame_completed_at = time.monotonic()
            box = event["box"]
            motor = CLOSE_DOOR if event["action"] == "close_door" else OPEN_DOOR
            led = LED_OFF if event["action"] == "close_door" else LED_ON
            reply = read_reply(
                serial_dev,
                reply_frame(box, motor, led),
            )
            if REQUIRE_REPLY and reply is None:
                reason = "ESP32 未在规定时间内返回匹配的回复帧"
                if CABINET_SERVER_URL:
                    failed_event_waiting_for_ack = (event_id, reason)
                else:
                    mark_serial_event_failed(event_id, reason)
                print(
                    f"[cabinet-serial] event {event_id} sent once but no valid "
                    "ESP32 reply; marking it failed without retry",
                    flush=True,
                )
                continue
            if CABINET_SERVER_URL:
                sent_event_waiting_for_ack = (event_id, reply)
            else:
                mark_serial_event_delivered(
                    event_id,
                    reply.hex(" ").upper() if reply else None,
                )
            print(
                f"[cabinet-serial] sent event {event_id}: "
                f"{frame.hex(' ').upper()} wrote={written}/{len(frame)} "
                f"status={event.get('status')} "
                f"box={event.get('box')} "
                f"action={event.get('action')} "
                f"reply={'ok' if reply else 'none'}",
                flush=True,
            )
    finally:
        close_uart(serial_dev)


def raise_system_exit() -> None:
    raise SystemExit(0)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: raise_system_exit())
    run()
