#!/usr/bin/env python3
"""Automated SIP audio loop test: host (baresip) <-> ESP32-S3-BOX-3."""
import argparse
import asyncio
import math
import os
import shutil
import socket
import struct
import sys
import tempfile
import wave
from pathlib import Path

from aioesphomeapi import APIClient, LogLevel


def find_baresip_mod_path() -> str:
    env_path = os.environ.get("BARESIP_MOD_PATH", "").strip()
    if env_path:
        return env_path
    candidates = [
        "/opt/homebrew/opt/baresip/lib/baresip/modules",
        "/usr/local/opt/baresip/lib/baresip/modules",
        "/usr/lib/baresip/modules",
        "/usr/lib/x86_64-linux-gnu/baresip/modules",
        "/usr/lib/aarch64-linux-gnu/baresip/modules",
    ]
    for path in candidates:
        if Path(path).is_dir():
            return path
    raise FileNotFoundError(
        "Could not locate baresip modules directory; set BARESIP_MOD_PATH"
    )


def get_lan_ip(target_ip: str) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((target_ip, 5060))
        return s.getsockname()[0]
    finally:
        s.close()


def analyze_wav(path: Path) -> dict:
    with wave.open(str(path), "rb") as w:
        nchan = w.getnchannels()
        sw = w.getsampwidth()
        sr = w.getframerate()
        nframes = w.getnframes()
        raw = w.readframes(nframes)
    if sw != 2 or nframes == 0:
        return {"channels": nchan, "sample_width": sw, "rate": sr, "frames": nframes, "duration_s": 0.0, "rms": 0.0, "peak": 0}
    samples = struct.unpack(f"<{nframes * nchan}h", raw)
    sq_sum = sum(x * x for x in samples)
    rms = math.sqrt(sq_sum / len(samples))
    peak = max(abs(x) for x in samples)
    skip = sr * nchan  # exclude first 1.0 s (call setup transient)
    active = samples[skip:] if len(samples) > skip else samples
    rms_active = math.sqrt(sum(x * x for x in active) / len(active)) if active else 0.0
    return {
        "channels": nchan,
        "sample_width": sw,
        "rate": sr,
        "frames": nframes,
        "duration_s": nframes / sr,
        "rms": rms,
        "peak": peak,
        "rms_dbfs": 20 * math.log10(rms / 32768.0) if rms > 0 else float("-inf"),
        "rms_active": rms_active,
        "rms_active_dbfs": 20 * math.log10(rms_active / 32768.0) if rms_active > 0 else float("-inf"),
    }


async def run_test(
    esp_host: str,
    hold_secs: float,
    direction: str,
    register: bool = False,
    registrar: str = "homeassistant.local",
    user: str = "",
    password: str = "",
    dial_target: str = "",
    source: str = "tone_1khz.wav",
    codec: str = "l16",
) -> int:
    if " " in source or "/" in source:
        raise ValueError("--source must be a filename without spaces or slashes")
    repo_root = Path(__file__).resolve().parents[2]
    src_wav = repo_root / "tools" / "sip_selftest" / source
    if not src_wav.exists():
        raise FileNotFoundError(f"Audio source not found: {src_wav}")
    out_dir = repo_root / "tools" / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"{direction}_pbx" if register else direction
    rx_wav = out_dir / f"rx_from_box_{suffix}.wav"
    if rx_wav.exists():
        rx_wav.unlink()

    esp_ip = socket.gethostbyname(esp_host)
    local_ip = get_lan_ip(esp_ip)
    mod_path = find_baresip_mod_path()

    cli = APIClient(esp_ip, 6053, None)
    await cli.connect(login=True)
    entities, services = await cli.list_entities_services()
    by_id = {e.object_id: e for e in entities}
    svc_by_name = {s.name: s for s in services}

    voip_state_key = by_id["voip_state"].key
    voip_state_ev = asyncio.Event()
    current_state = {"val": ""}

    def on_state(st):
        if st.key == voip_state_key:
            current_state["val"] = getattr(st, "state", "")
            print(f"[ESP state] voip_state={current_state['val']}")
            voip_state_ev.set()

    def on_log(msg):
        line = msg.message.decode(errors="replace")
        if any(k in line.lower() for k in ("voip", "audio_stack", "rtp", "sip", "codec", "es7210", "es8311")):
            print(f"[ESP log] {line}")

    cli.subscribe_states(on_state)
    cli.subscribe_logs(on_log, log_level=LogLevel.LOG_LEVEL_INFO)

    cfg_dir = Path(tempfile.mkdtemp(prefix="baresip_selftest_"))
    try:
        l16_line = "module l16.so\n" if codec == "l16" else ""
        (cfg_dir / "config").write_text(
            f"poll_method select\n"
            f"sip_listen {local_ip}:5070\n"
            f"module_path {mod_path}\n"
            f"module account.so\n"
            f"module stdio.so\n"
            f"module menu.so\n"
            f"{l16_line}"
            f"module g711.so\n"
            f"module aufile.so\n"
            f"module auresamp.so\n"
            f"module auconv.so\n"
            f"audio_source aufile,../sip_selftest/{source}\n"
            f"audio_player aufile,rx_from_box_{suffix}.wav\n"
            f"ausrc_srate 16000\n"
            f"ausrc_channels 1\n"
            f"auplay_srate 16000\n"
            f"auplay_channels 1\n"
        )
        ans_mode = ";answermode=auto" if direction in ("esp_to_mac", "listen_only") else ""
        if register:
            if not user or not password:
                raise ValueError("--user and --password are required when --register is set")
            reg_host = socket.gethostbyname(registrar)
            acct_line = f"<sip:{user}@{reg_host}>;auth_pass={password};regint=60{ans_mode}\n"
        else:
            reg_host = registrar
            acct_line = f"<sip:selftest@{local_ip}:5070>;regint=0{ans_mode}\n"
        (cfg_dir / "accounts").write_text(acct_line)

        proc = await asyncio.create_subprocess_exec(
            "baresip", "-f", str(cfg_dir), "-s",
            cwd=str(out_dir),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        baresip_lines = []

        async def read_baresip():
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode(errors="replace").rstrip()
                baresip_lines.append(text)
                if any(k in text for k in ("Call", "INVITE", "200 OK", "488", "403", "RTP", "L16", "established", "closed", "error", "Error", "aufile", "registered")):
                    print(f"[baresip] {text}")

        reader_task = asyncio.create_task(read_baresip())
        await asyncio.sleep(2.5 if register else 1.5)

        idle_deadline = asyncio.get_event_loop().time() + 15.0
        while current_state["val"] and current_state["val"] != "idle":
            rem = idle_deadline - asyncio.get_event_loop().time()
            if rem <= 0:
                break
            voip_state_ev.clear()
            try:
                await asyncio.wait_for(voip_state_ev.wait(), timeout=rem)
            except asyncio.TimeoutError:
                break

        if direction == "listen_only":
            print(f"Listening for incoming SIP call from {esp_ip} on {local_ip}:5070 for {hold_secs}s...")
            await asyncio.sleep(hold_secs)
            if proc.stdin is not None:
                proc.stdin.write(b"/hangup\n")
                await proc.stdin.drain()
                await asyncio.sleep(0.5)
                proc.stdin.write(b"/quit\n")
                await proc.stdin.drain()
            try:
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                proc.terminate()
                await proc.wait()
            await reader_task
            await cli.disconnect()
            if rx_wav.exists():
                stats = analyze_wav(rx_wav)
                print(f"Recorded WAV: {rx_wav}")
                print(f"WAV stats: {stats}")
            return 0

        if direction == "mac_to_esp":
            assert proc.stdin is not None
            dest = dial_target if dial_target else (f"101@{reg_host}" if register else f"sip:office@{esp_ip}:5060")
            if register and not dest.startswith("sip:") and "@" not in dest:
                dest = f"sip:{dest}@{reg_host}"
            elif register and not dest.startswith("sip:"):
                dest = f"sip:{dest}"
            print(f"Dialing {dest} from baresip...")
            proc.stdin.write(f"/dial {dest}\n".encode())
            await proc.stdin.drain()

            deadline = asyncio.get_event_loop().time() + 10.0
            while current_state["val"] != "ringing":
                rem = deadline - asyncio.get_event_loop().time()
                if rem <= 0:
                    print("ERROR: ESP never entered 'ringing' state")
                    break
                voip_state_ev.clear()
                try:
                    await asyncio.wait_for(voip_state_ev.wait(), timeout=rem)
                except asyncio.TimeoutError:
                    break

            if current_state["val"] == "ringing":
                print("Calling ESP answer_call service...")
                await cli.execute_service(svc_by_name["answer_call"], {})
        else:
            if register:
                dest = dial_target or user
                print(f"Calling ESP start_call_on_line(ha) -> {dest} ...")
                await cli.execute_service(
                    svc_by_name["start_call_on_line"],
                    {"dest": dest, "line": "ha", "send_video": False, "receive_video": False},
                )
            else:
                print(f"Calling ESP start_call_on_line(direct) -> sip:selftest@{local_ip}:5070 ...")
                await cli.execute_service(
                    svc_by_name["start_call_on_line"],
                    {"dest": f"sip:selftest@{local_ip}:5070", "line": "direct", "send_video": False, "receive_video": False},
                )

        deadline = asyncio.get_event_loop().time() + 10.0
        while current_state["val"] != "in_call":
            rem = deadline - asyncio.get_event_loop().time()
            if rem <= 0:
                print(f"ERROR: ESP did not reach in_call (state={current_state['val']})")
                break
            voip_state_ev.clear()
            try:
                await asyncio.wait_for(voip_state_ev.wait(), timeout=rem)
            except asyncio.TimeoutError:
                break

        reached_in_call = current_state["val"] == "in_call"
        if reached_in_call:
            print(f"Call established! Holding for {hold_secs}s...")
            await asyncio.sleep(hold_secs)
            cli.button_command(by_id["voip_diagnostics"].key)
            await asyncio.sleep(1.0)

        if proc.stdin is not None:
            proc.stdin.write(b"/hangup\n")
            await proc.stdin.drain()
        await asyncio.sleep(0.5)
        await cli.execute_service(svc_by_name["hangup_call"], {})
        await asyncio.sleep(1.0)
        if proc.stdin is not None:
            proc.stdin.write(b"/quit\n")
            await proc.stdin.drain()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            proc.terminate()
            await proc.wait()
        await reader_task

        await cli.disconnect()

        print("\n=== Test Summary ===")
        print(f"Direction: {direction}")
        print(f"Reached in_call: {reached_in_call}")
        if rx_wav.exists():
            stats = analyze_wav(rx_wav)
            print(f"Recorded WAV: {rx_wav}")
            print(f"WAV stats: {stats}")
            if reached_in_call and stats["frames"] > 0 and stats["rms"] > 0:
                print("RESULT: PASS (non-silent audio received from ESP)")
                return 0
            print("RESULT: FAIL (no audio or silent WAV)")
            return 1
        else:
            print(f"RESULT: FAIL ({rx_wav} not created)")
            print("--- Last 30 baresip lines ---")
            for line in baresip_lines[-30:]:
                print(line)
            return 1
    finally:
        shutil.rmtree(cfg_dir, ignore_errors=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("esp_host", nargs="?", default="s3-box-office.local")
    p.add_argument("--hold", type=float, default=8.0)
    p.add_argument("--direction", choices=["mac_to_esp", "esp_to_mac", "listen_only"], default="mac_to_esp")
    p.add_argument("--register", action="store_true", help="Register baresip to HA VoIP Stack PBX instead of direct SIP")
    p.add_argument("--registrar", default="homeassistant.local", help="SIP registrar IP/host")
    p.add_argument("--user", default="", help="SIP username for --register")
    p.add_argument("--password", default="", help="SIP password for --register")
    p.add_argument("--dial", default="", help="Dial target/extension (default 101 for mac_to_esp, --user for esp_to_mac)")
    p.add_argument("--source", default="tone_1khz.wav", help="WAV filename in tools/sip_selftest (no spaces)")
    p.add_argument("--codec", choices=["l16", "g711"], default="l16", help="Audio codec family to offer in baresip")
    args = p.parse_args()
    sys.exit(
        asyncio.run(
            run_test(
                args.esp_host,
                args.hold,
                args.direction,
                register=args.register,
                registrar=args.registrar,
                user=args.user,
                password=args.password,
                dial_target=args.dial,
                source=args.source,
                codec=args.codec,
            )
        )
    )


if __name__ == "__main__":
    main()
