# AGENTS.md — AI Coding Agent Guide

This repository is structured for agent-assisted ("vibe-coded") development with a **closed hardware verification loop**: validate ESPHome YAML locally, flash over USB or OTA, verify live SIP/RTP audio with `baresip`, and inspect the rendered 320x240 LVGL screen + touch behavior over the native API.

---

## Repository Map

- `esphome/office.yaml`, `room1.yaml`, `room2.yaml`: Per-device ESPHome entrypoints (`name`, `friendly_name`, `allow_broadcast`).
- `esphome/common/box3_intercom.yaml`: Shared `esp32-s3-box-3-aec` base config (`firmware_features`, I2C/I2S pins, `voip_low_cost` AEC, standalone API flags).
- `esphome/common/box3_ui.yaml`: 320x240 LVGL touchscreen UI, `allow_broadcast` filter, `esp_screenshot`, and `lvgl_touch_diagnostic`.
- `esphome/secrets.yaml.example`: Template for `esphome/secrets.yaml` (gitignored).
- `homeassistant/dashboard_intercom.yaml`: Two-tab Lovelace dashboard (`Intercom` per-user view + `ESP Devices` mirror/tile view + `kiosk-mode`).
- `homeassistant/automations.yaml`: Mobile `voip_stack.call_received`/`call_ended` push alerts and Fully Kiosk tablet wake automations.
- `tools/ha/ha_ws.py`: Home Assistant REST + WebSocket CLI helper (reads `HA_TOKEN` and optional `HA_URL` from env).
- `tools/sip_selftest/`: Automated bidirectional `baresip` audio loop (`call_box.sh`, `call_box.py`, test WAVs).
- `tools/screenshot.sh`, `tools/screenshot.py`: Triggers `esp_screenshot` and saves `screen.jpg`.
- `tools/tap.py`: Injects LVGL touch events via the native `touch(x, y)` API service.

---

## Non-Negotiable Architecture Rules & Pitfalls

Read these before changing any YAML, C++ lambda, or HA automation:

1. **Always use a space-free `ESPHOME_BUILD_PATH` if the repo path contains spaces:**
   - `esphome__micro-opus` CMake fails with `file(TO_NATIVE_PATH ...)` when the build path has spaces.
   - Always invoke ESPHome as:
     ```bash
     ESPHOME_BUILD_PATH=/tmp/esphome_build esphome config esphome/office.yaml
     ESPHOME_BUILD_PATH=/tmp/esphome_build esphome compile esphome/office.yaml
     ```
2. **Respect the internal SRAM budget (`firmware_features`):**
   - Audio DMA, Wi-Fi, and `esp_aec` share scarce **internal SRAM** (~`71 KB` free post-call with our trimmed profile).
   - Keep `firmware_features: [voip, directory, display, sensor_dock, diagnostics]`.
   - Do **not** re-add heavy voice-assistant/music/wake-word features (`voice`, `wake_word`, `music`, `sendspin`) or switch AEC to `voip_high_perf` (`21 KB` free) unless you measure `audio_stack` `internal_free` and `largest_internal` during an active SIP call.
   - Do **not** remove `directory` — HA VoIP Stack requires `ldap_directory` to push the phonebook to BOX-3 units.
3. **Keep `aec_initial_mode: voip_low_cost`:**
   - Linear wake-word modes (`sr_*`) leak strong speaker-to-mic echo (`-38.68 dBFS`). `voip_low_cost` drops echo to ~`-60 dBFS`.
   - Note that HA's `select.<device>_aec_mode` restores over NVS at boot; keep it synced to `voip_low_cost` in HA after flashing.
4. **Hardware I2C buses on ESP32-S3-BOX-3 are split:**
   - Internal codec/touch bus: `SDA=GPIO8`, `SCL=GPIO18` (ES7210, ES8311, GT911).
   - External sensor dock bus: `SDA=GPIO41`, `SCL=GPIO40` (AHT20). Do not swap them.
5. **Broadcast & DND guards (`allow_broadcast` / `dnd_duration_s`):**
   - `box3_ui.yaml` blocks selecting or dialing `"All"`, `"Tous"`, `"Alle"`, or `"199"` when `allow_broadcast` is `"false"` (on tap, `btn_call`, `ui_refresh`). Keep those checks aligned if you rename your paging group.
   - `box3_ui.yaml` extends `home_button` (front bezel circle) to run `dnd_toggle` (`dnd_switch` + `dnd_until_ms` countdown for `${dnd_duration_s}` seconds, default `900`). Keep `dnd_switch` from `voip/call_settings.yaml` enabled.
   - Avoid using LVGL APIs deprecated by ESP-IDF 5 / LVGL 8 vs 9 mismatches — verify `esphome compile` cleanly.
6. **Home Assistant HTTPS requirement:**
   - Browser/Companion softphones require HTTPS (`https://<domain>`) for `getUserMedia()` mic access and OAuth2 PKCE login. Plain HTTP can stall unauthenticated Chromium loads.
7. **Never commit secrets or hardware backups:**
   - Never commit `esphome/secrets.yaml`, `.bin` flash backups, `.pyc` files, `HA_TOKEN`, SIP passwords, real LAN IPs/MACs, or custom domain names.
8. **USB Flashing:**
   - Normal flashing over USB-Serial/JTAG (`/dev/cu.usbmodem*`) auto-resets into bootloader; do not tell users to hold `BOOT`/`RESET` unless firmware crashes or light-sleeps before USB enumerates.

---

## Standard Dev & Verification Workflow

Always validate locally (`esphome config` / `compile`) before flashing hardware:

```bash
# 1. Validate and compile
ESPHOME_BUILD_PATH=/tmp/esphome_build esphome config esphome/office.yaml
ESPHOME_BUILD_PATH=/tmp/esphome_build esphome compile esphome/office.yaml

# 2. Flash (USB for first flash / recovery, or OTA by IP/mDNS)
ESPHOME_BUILD_PATH=/tmp/esphome_build esphome upload --device /dev/cu.usbmodem101 esphome/office.yaml
ESPHOME_BUILD_PATH=/tmp/esphome_build esphome upload --device s3-box-office.local esphome/office.yaml

# 3. Verify UI and touch loop
./tools/screenshot.sh s3-box-office.local -o tools/out/screen.jpg
./tools/tap.py 160 88 --host s3-box-office.local

# 4. Verify bidirectional SIP audio + RMS stats
./tools/sip_selftest/call_box.sh s3-box-office.local --hold 6 --direction mac_to_esp
./tools/sip_selftest/call_box.sh s3-box-office.local --hold 5 --direction esp_to_mac
```

### Interacting with Home Assistant (`tools/ha/ha_ws.py`)

Export `HA_URL` and `HA_TOKEN` in your shell (never hardcode them in repo files):

```bash
export HA_URL="http://homeassistant.local:8123"
export HA_TOKEN="<LONG_LIVED_ACCESS_TOKEN>"

python3 tools/ha/ha_ws.py rest GET /api/states/sensor.voip_phonebook
python3 tools/ha/ha_ws.py ws '{"type":"lovelace/config","url_path":"dashboard-intercom"}'
```

Note that `voip_stack` configures phones and paging groups using HA **config subentries** (`/api/config/config_entries/subentries/flow`), not legacy top-level `options/flow`.

## Code Style

- Keep per-device YAMLs minimal (`substitutions:` + `!include common/box3_intercom.yaml`). Put shared behavior in `esphome/common/`.
- If you add or rename HA automations, Lovelace cards, or ESPHome features, update `README.md` and this `AGENTS.md` in the same change.
