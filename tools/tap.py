#!/usr/bin/env python3
"""Inject a logical LVGL tap via ESPHome native API action `touch(x, y)`."""
import argparse
import asyncio
import os
import sys
from pathlib import Path

_VENV_PY = Path(__file__).resolve().parents[1] / ".venv" / "bin" / "python"
if _VENV_PY.exists() and Path(sys.executable).resolve() != _VENV_PY.resolve():
    os.execv(str(_VENV_PY), [str(_VENV_PY), __file__, *sys.argv[1:]])

from aioesphomeapi import APIClient


async def tap(host: str, x: int, y: int) -> int:
    cli = APIClient(host, 6053, None)
    await cli.connect(login=True)
    _, services = await cli.list_entities_services()
    svc = next((s for s in services if s.name == "touch"), None)
    if svc is None:
        print("ERROR: 'touch' API action not found on device", file=sys.stderr)
        await cli.disconnect()
        return 1
    await cli.execute_service(svc, {"x": x, "y": y})
    await asyncio.sleep(0.25)
    await cli.disconnect()
    print(f"Tapped ({x}, {y}) on {host}")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)
    p.add_argument("--host", default="s3-box-office.local")
    args = p.parse_args()
    sys.exit(asyncio.run(tap(args.host, args.x, args.y)))


if __name__ == "__main__":
    main()
