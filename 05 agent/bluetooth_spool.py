#!/usr/bin/env python3
"""Expose inventory updates over an authenticated Bluetooth SPP connection."""

from __future__ import annotations

import re
import signal
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from cabinet_bridge import next_bluetooth_event, mark_bluetooth_event_delivered


DEVICE = "/dev/rfcomm0"
CHANNEL = "1"
PAIRING_SECONDS = 300
AGENT: subprocess.Popen[str] | None = None
PAIRING_TIMER: threading.Timer | None = None


def run_checked(*args: str) -> None:
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL)


def clear_spp_records() -> None:
    result = subprocess.run(
        ["sdptool", "browse", "local"],
        check=False,
        capture_output=True,
        text=True,
    )
    handles = re.findall(
        r"Service Name:\s+Serial Port.*?"
        r"Service RecHandle:\s+(0x[0-9a-fA-F]+)",
        result.stdout,
        flags=re.DOTALL,
    )
    for handle in handles:
        subprocess.run(
            ["sdptool", "del", handle],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def prepare_adapter() -> None:
    global AGENT

    AGENT = subprocess.Popen(
        ["bluetoothctl"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    assert AGENT.stdin is not None
    AGENT.stdin.write(
        "agent NoInputNoOutput\n"
        "default-agent\n"
        f"discoverable-timeout {PAIRING_SECONDS}\n"
        "system-alias PineaCam Cabinet\n"
        "power on\n"
        "pairable on\n"
        "discoverable on\n"
    )
    AGENT.stdin.flush()
    time.sleep(1)
    if AGENT.poll() is not None:
        raise RuntimeError("bluetoothctl exited while configuring the adapter")


def close_pairing_window() -> None:
    subprocess.run(
        ["bluetoothctl", "discoverable", "off"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        ["bluetoothctl", "pairable", "off"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    print("[cabinet-bluetooth] pairing window closed", flush=True)


def run_session(device: str) -> None:
    fd = os.open(device, os.O_WRONLY | os.O_NOCTTY)
    try:
        while True:
            event = next_bluetooth_event()
            if event is None:
                time.sleep(0.25)
                continue
            event_id, payload = event
            data = (payload + "\n").encode("utf-8")
            offset = 0
            while offset < len(data):
                offset += os.write(fd, data[offset:])
            mark_bluetooth_event_delivered(event_id)
            print(f"[cabinet-bluetooth] sent inventory event {event_id}", flush=True)
    finally:
        os.close(fd)


def run_server() -> None:
    global PAIRING_TIMER
    prepare_adapter()
    clear_spp_records()
    run_checked("sdptool", "add", "SP")
    PAIRING_TIMER = threading.Timer(PAIRING_SECONDS, close_pairing_window)
    PAIRING_TIMER.daemon = True
    PAIRING_TIMER.start()
    print(
        f"[cabinet-bluetooth] SPP channel {CHANNEL} ready; "
        f"pairing window {PAIRING_SECONDS}s",
        flush=True,
    )
    try:
        subprocess.run(
            [
                "rfcomm",
                "--device",
                "hci0",
                "--raw",
                "watch",
                DEVICE,
                CHANNEL,
                sys.executable,
                str(Path(__file__).resolve()),
                "--session",
                "{}",
            ],
            check=True,
        )
    finally:
        if PAIRING_TIMER is not None:
            PAIRING_TIMER.cancel()
        close_pairing_window()
        if AGENT is not None:
            AGENT.terminate()
            try:
                AGENT.wait(timeout=2)
            except subprocess.TimeoutExpired:
                AGENT.kill()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--session":
        run_session(sys.argv[2])
    else:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        run_server()
