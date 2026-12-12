#!/usr/bin/env python3
"""Minimal Home Assistant WebSocket & REST helper. Reads HA_TOKEN and optional HA_URL from env."""
import asyncio
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

_VENV_PY = Path(__file__).resolve().parents[2] / ".venv" / "bin" / "python"
if _VENV_PY.exists() and Path(sys.executable).resolve() != _VENV_PY.resolve():
    os.execv(str(_VENV_PY), [str(_VENV_PY), __file__, *sys.argv[1:]])

import websockets

BASE_URL = os.environ.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")


def get_token() -> str:
    tok = os.environ.get("HA_TOKEN", "").strip()
    if not tok:
        raise RuntimeError("HA_TOKEN environment variable is required")
    return tok


def rest(method: str, path: str, data: dict | None = None, timeout: float = 30.0):
    url = f"{BASE_URL}{path}"
    headers = {"Authorization": f"Bearer {get_token()}", "Content-Type": "application/json"}
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {e.code} {method} {path}: {raw}") from e


async def ws_call(msg_type: str, **payload):
    ws_url = BASE_URL.replace("http://", "ws://").replace("https://", "wss://") + "/api/websocket"
    async with websockets.connect(ws_url, max_size=32 * 1024 * 1024) as ws:
        hello = json.loads(await ws.recv())
        assert hello.get("type") == "auth_required", hello
        await ws.send(json.dumps({"type": "auth", "access_token": get_token()}))
        auth = json.loads(await ws.recv())
        if auth.get("type") != "auth_ok":
            raise RuntimeError(f"WS auth failed: {auth}")
        req = {"id": 1, "type": msg_type, **payload}
        await ws.send(json.dumps(req))
        while True:
            resp = json.loads(await ws.recv())
            if resp.get("id") == 1:
                if not resp.get("success", False):
                    raise RuntimeError(f"WS error on {msg_type}: {resp.get('error')}")
                return resp.get("result")


def call(msg_type: str, **payload):
    return asyncio.run(ws_call(msg_type, **payload))


def flow_start(handler: str, show_advanced_options: bool = True):
    return rest("POST", "/api/config/config_entries/flow", {"handler": handler, "show_advanced_options": show_advanced_options})


def flow_step(flow_id: str, user_input: dict | None = None):
    return rest("POST", f"/api/config/config_entries/flow/{flow_id}", user_input or {})


def options_start(entry_id: str, show_advanced_options: bool = True):
    return rest("POST", "/api/config/config_entries/options/flow", {"handler": entry_id, "show_advanced_options": show_advanced_options})


def options_step(flow_id: str, user_input: dict | None = None):
    return rest("POST", f"/api/config/config_entries/options/flow/{flow_id}", user_input or {})


def main():
    if len(sys.argv) < 2:
        print("Usage: ha_ws.py rest <METHOD> <PATH> [JSON] | ws <type> [JSON]", file=sys.stderr)
        sys.exit(2)
    mode = sys.argv[1]
    if mode == "rest":
        method, path = sys.argv[2], sys.argv[3]
        data = json.loads(sys.argv[4]) if len(sys.argv) > 4 else None
        print(json.dumps(rest(method, path, data), indent=2))
    elif mode == "ws":
        msg_type = sys.argv[2]
        payload = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
        print(json.dumps(call(msg_type, **payload), indent=2))
    else:
        print(f"Unknown mode {mode}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
