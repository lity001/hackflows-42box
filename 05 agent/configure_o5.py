#!/usr/bin/env python3
"""Merge the cabinet prompt and HTTP tools into the board's O5 user config."""

import json
import os
from pathlib import Path
from urllib.parse import urlsplit


APP_DIR = Path("/maixapp/modelbest/current/apps/map_omni_cam2")
DEFAULT_CONFIG = APP_DIR / "config.example.json"
USER_CONFIG = Path("/root/o5_config.json")
TOOL_CONFIG = Path(__file__).resolve().with_name("o5-tools.example.json")


def read_object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def main() -> None:
    config = read_object(USER_CONFIG if USER_CONFIG.exists() else DEFAULT_CONFIG)
    overlay = read_object(TOOL_CONFIG)
    server_url = os.environ.get(
        "CABINET_SERVER_URL", "http://127.0.0.1:8765"
    ).rstrip("/")
    parsed_server_url = urlsplit(server_url)
    if (
        parsed_server_url.scheme not in ("http", "https")
        or not parsed_server_url.netloc
        or parsed_server_url.query
        or parsed_server_url.fragment
    ):
        raise ValueError("CABINET_SERVER_URL must be an http(s) base URL")

    foreground = config.setdefault("foreground", {})
    tools = config.setdefault("tools", {})
    custom = tools.setdefault("custom", {})
    if not all(isinstance(value, dict) for value in (foreground, tools, custom)):
        raise ValueError("O5 config foreground/tools/custom values must be objects")

    foreground["protocolVersion"] = "5"
    foreground["omniMode"] = "video"
    foreground["taskPrompt"] = overlay["taskPrompt"]

    http_tools = custom.setdefault("http", [])
    if not isinstance(http_tools, list):
        raise ValueError("O5 config tools.custom.http must be a list")
    cabinet_tools = overlay["tools"]["custom"]["http"]
    for tool in cabinet_tools:
        tool_path = urlsplit(tool["url"]).path
        tool["url"] = f"{server_url}{tool_path}"
    cabinet_names = {tool["name"] for tool in cabinet_tools}
    custom["http"] = [
        tool for tool in http_tools
        if not isinstance(tool, dict) or tool.get("name") not in cabinet_names
    ] + cabinet_tools

    temporary = USER_CONFIG.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.chmod(temporary, 0o600)
    os.replace(temporary, USER_CONFIG)
    print(f"Updated {USER_CONFIG} with {len(cabinet_tools)} cabinet tools.")


if __name__ == "__main__":
    main()
