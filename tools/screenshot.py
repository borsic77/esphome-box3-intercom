#!/usr/bin/env python3
"""Trigger esp_screenshot capture over ESPHome native API and download JPEG."""
import argparse
import asyncio
import os
import sys
import urllib.request
from pathlib import Path

_VENV_PY = Path(__file__).resolve().parents[1] / ".venv" / "bin" / "python"
if _VENV_PY.exists() and Path(sys.executable).resolve() != _VENV_PY.resolve():
    os.execv(str(_VENV_PY), [str(_VENV_PY), __file__, *sys.argv[1:]])

from aioesphomeapi import APIClient


async def capture(host: str, out_path: Path, timeout: float) -> int:
    cli = APIClient(host, 6053, None)
    await cli.connect(login=True)
    entities, services = await cli.list_entities_services()
    by_id = {e.object_id: e for e in entities}
    svc_by_name = {s.name: s for s in services}

    if "take_screenshot" not in svc_by_name:
        print("ERROR: take_screenshot API action not found on device", file=sys.stderr)
        await cli.disconnect()
        return 1

    id_key = by_id["screenshot_id"].key if "screenshot_id" in by_id else None
    status_key = by_id["screenshot_status"].key if "screenshot_status" in by_id else None

    state = {"id": None, "status": None}
    changed = asyncio.Event()
    initial_seen = asyncio.Event()
    initial_id = {"val": None}

    def on_state(st):
        if id_key is not None and st.key == id_key:
            val = getattr(st, "state", "")
            state["id"] = val
            if initial_id["val"] is None:
                initial_id["val"] = val
                initial_seen.set()
            elif val != initial_id["val"]:
                changed.set()
        elif status_key is not None and st.key == status_key:
            state["status"] = getattr(st, "state", "")

    cli.subscribe_states(on_state)
    if id_key is not None:
        try:
            await asyncio.wait_for(initial_seen.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            pass

    prev_id = state["id"]
    print(f"Previous Screenshot ID: {prev_id!r}, triggering capture...")
    await cli.execute_service(svc_by_name["take_screenshot"], {})

    try:
        await asyncio.wait_for(changed.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        print(f"WARNING: Timed out waiting for Screenshot ID change (status={state['status']!r})")
    await asyncio.sleep(0.2)
    await cli.disconnect()

    url = f"http://{host}/esp_screenshot/screen/image.jpg?capture={state['id'] or 'latest'}"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(url, str(out_path))
    size = out_path.stat().st_size
    print(f"Saved {out_path} ({size} bytes), ID={state['id']!r}, status={state['status']!r}")
    return 0 if size > 0 else 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument("host", nargs="?", default="s3-box-office.local")
    p.add_argument("-o", "--out", default=str(Path(__file__).resolve().parent / "out" / "screen.jpg"))
    p.add_argument("--timeout", type=float, default=10.0)
    args = p.parse_args()
    sys.exit(asyncio.run(capture(args.host, Path(args.out), args.timeout)))


if __name__ == "__main__":
    main()
