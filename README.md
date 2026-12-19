# ESP32-S3-BOX-3 Home Assistant Intercom

A practical family home intercom built on top of an existing **Home Assistant** setup using inexpensive **ESP32-S3-BOX-3** endpoints (`ESP32-S3-BOX-3-SENSOR` dock) alongside your phones and an optional Android wall tablet. Beyond room-to-room calling around the house, it lets kids tap a single touchscreen contact at home to call their parents' phones directly—handy when parents step out for a walk without needing a separate phone plan or smart speaker ecosystem.

Under the hood, each BOX-3 runs native full-duplex SIP/RTP firmware from [`n-IA-hane/esphome-intercom`](https://github.com/n-IA-hane/esphome-intercom) (**VoIP Stack**), paired with the **VoIP Stack Home Assistant integration** as the central PBX.

## Features

- **True full-duplex SIP/RTP on the ESP32-S3:** Streams `L16` PCM directly over LAN RTP (`5060` SIP / `40000` RTP) with on-chip ESP-AEC acoustic echo cancellation (`voip_low_cost`).
- **Home Assistant VoIP Stack PBX:** Zero external Asterisk server needed. Adopting a BOX-3 in Home Assistant automatically provisions its SIP account and syncs contacts over LDAP (`1389`).
- **320x240 LVGL Touchscreen UI ([`esphome/common/box3_ui.yaml`](esphome/common/box3_ui.yaml)):**
  - Tap contact card to cycle destinations (`Tap: cycle | Btn: call`)
  - Physical top-left `GPIO0` button or on-screen **`CALL` / `ANSWER` / `DECLINE` / `CANCEL` / `HANG UP`**
  - Front-bezel capacitive **Home button** (`home_button`, red circle below the screen) toggles a **15-minute auto-expiring Do Not Disturb** mode (`DND 15m`) so rooms get peace and quiet without staying muted forever
  - Optional **`allow_broadcast: "false"`** guard (skips the `All` / `199` paging group on kids' rooms so they can only call individual stations)
  - Live sensor footer from the `BOX-3-SENSOR` dock (`Temperature | Humidity | Room: Occupied/Free`)
- **Home Assistant Dashboard & Automations ([`homeassistant/`](homeassistant/)):**
  - Per-user Lovelace cards (`My Phone`) + `ESP Devices` mirror/sensor tab + optional `kiosk-mode` lockdown for an Android wall tablet
  - Android high-priority push notifications with one-tap **Answer** (`/?voip_answer=1`) even when the HA Companion app is backgrounded
  - Automatic screen wake + bring-to-foreground for a **Fully Kiosk Browser** wall tablet
- **Automated Closed-Loop Dev Tools ([`tools/`](tools/)):**
  - Bidirectional `baresip` SIP audio self-test (`tools/sip_selftest/call_box.sh`)
  - Native-API screen capture (`tools/screenshot.sh`) and LVGL touch injection (`tools/tap.py`)

---

## Architecture

```mermaid
flowchart LR
  B1["ESP32-S3-BOX-3<br/>(SIP 5060 / RTP 40000)"] <-->|"SIP + RTP (L16) & LDAP 1389"| PBX["Home Assistant PBX<br/>(VoIP Stack Integration)"]
  B2["ESP32-S3-BOX-3<br/>(Room 1 / Room 2)"] <-->|"SIP + RTP (L16) & LDAP 1389"| PBX
  PBX <-->|"HTTPS WebRTC / WebAudio"| TAB["Android Wall Tablet<br/>(Fully Kiosk Browser)"]
  PBX <-->|"HTTPS WebAudio + Push URI"| MOB["Mobile Phones<br/>(HA Companion / Native SIP)"]
```

### Why Native SIP Instead of ESPHome `media_player` + `ha-sip`?

ESPHome's `media_player` component only *receives* audio (TTS/URLs) and cannot stream live microphone audio uplink to Asterisk. Running `voip_stack` directly on the BOX-3 solves bidirectional audio natively, while trimming `firmware_features` to `[voip, directory, display, sensor_dock, diagnostics]` keeps ~`64–71 KB` of internal SRAM free during active calls.

---

## Hardware & Pinout (`ESP32-S3-BOX-3` + Sensor Dock)

- **Internal Codec / Touch I2C:** `SDA=GPIO8`, `SCL=GPIO18` (ES7210 ADC, ES8311 DAC, GT911 touchscreen)
- **External Sensor Dock I2C:** `SDA=GPIO41`, `SCL=GPIO40` (AHT20 temperature/humidity)
- **Radar Presence:** `GPIO21` (`AT581X` on dock)
- **Shared Full-Duplex I2S:** `MCLK=GPIO2`, `BCLK=GPIO17`, `LRCLK=GPIO45`, `DIN=GPIO16`, `DOUT=GPIO15`
- **Speaker Amp Enable:** `GPIO46` | **User Button:** `GPIO0` | **Backlight:** `GPIO47`

### AEC & Memory Tuning

Measured against `speech_16k.wav` at `100%` speaker volume with `esphome/common/box3_intercom.yaml`:

| Mode | Echo Level (`rms_active_dbfs`) | Internal SRAM Free (Post-Call) | Result |
| --- | --- | --- | --- |
| AEC Off | `-29.64 dBFS` | `70,459 B` (in call) | Raw speaker-to-mic coupling |
| `sr_high_perf` (wake-word default) | `-38.68 dBFS` | — | Audible echo (linear AEC only) |
| `voip_high_perf` | `-62.45..-68.04 dBFS` | `21,443 B` | Exhausts internal SRAM |
| **`voip_low_cost` (Selected)** | **`-58.19..-61.77 dBFS`** | **`71,079 B`** | Clean duplex audio with healthy heap |

> [!NOTE]
> Once adopted in Home Assistant, make sure `select.<device>_aec_mode` matches `voip_low_cost` because the audio controls package restores the saved select entity at boot.
>
> **Gentle Ringtone & Outgoing Ringback:** Upstream's default ringtone plays near full scale (`-0.3 dBFS`). [`esphome/common/box3_intercom.yaml`](esphome/common/box3_intercom.yaml) replaces `voip_ringing_sound` with a softer two-tone chime ([`esphome/common/sounds/soft_chime.flac`](esphome/common/sounds/soft_chime.flac), `-9 dBFS` peak) and sets `announcement_input_attenuation_db: "8"` (`-8 dB` on the ringtone channel) so calls don't blast nearby rooms while keeping in-call voice volume at `100%`. When calling another station, `voip_start_ringback` also plays a soft `425 Hz` European-cadence ringback tone ([`esphome/common/sounds/ringback.flac`](esphome/common/sounds/ringback.flac), `1 s` on / `3 s` off, `-12 dBFS` peak) while the remote station is ringing (`Ringing...`). Upstream `n-IA-hane` components are pinned to commits compatible with ESPHome `2026.11.2`.

---

## Setup Guide

### 1. Prerequisites

- **Home Assistant `>= 2026.11.1`** with the **VoIP Stack** custom integration installed.
- **HTTPS URL for Home Assistant** (reverse proxy such as Caddy/Nginx/Cloudflare): Chromium and Android WebView require a secure context (`https://`) for `getUserMedia()` microphone access and OAuth2 PKCE login.
- **Python virtualenv / ESPHome** (`esphome >= 2026.11`, `esptool`, `aioesphomeapi`, `websockets`) and optionally `baresip` for automated audio tests.

### 2. Configure & Flash the ESP32-S3-BOX-3

1. Copy Wi-Fi credentials:
   ```bash
   cp esphome/secrets.yaml.example esphome/secrets.yaml
   # Edit esphome/secrets.yaml with your wifi_ssid and wifi_password
   ```
2. Back up the 16 MB factory flash first (recommended):
   ```bash
   esptool -p /dev/cu.usbmodem101 -b 921600 read-flash 0 0x1000000 backups/box3_factory.bin
   ```
3. Compile and flash over USB-C (no button presses needed; if factory RainMaker light-sleep drops USB, tap side `RESET`):
   ```bash
   # Use ESPHOME_BUILD_PATH without spaces if your repo directory contains spaces
   ESPHOME_BUILD_PATH=/tmp/esphome_build esphome config esphome/office.yaml
   ESPHOME_BUILD_PATH=/tmp/esphome_build esphome upload --device /dev/cu.usbmodem101 esphome/office.yaml
   ```
   Use [`esphome/room1.yaml`](esphome/room1.yaml) / [`esphome/room2.yaml`](esphome/room2.yaml) for stations that should have `allow_broadcast: "false"`.

### 3. Home Assistant & VoIP Stack Configuration

1. Adopt each BOX-3 via **Settings → Devices & Services → ESPHome**. VoIP Stack will automatically provision a managed SIP account and push the HA LDAP phonebook (`directory` feature) to each unit.
2. Add extensions for browser/tablet/mobile users (`Wall Tablet` `104`, `Mobile 1` `105`, `Mobile 2` `106`, etc.) and optionally a paging group (`All`, extension `199`).
3. Create the `/dashboard-intercom` dashboard using [`homeassistant/dashboard_intercom.yaml`](homeassistant/dashboard_intercom.yaml) and replace placeholder `<...>` user/device IDs.
4. Import the mobile push and tablet wake automations from [`homeassistant/automations.yaml`](homeassistant/automations.yaml).
5. On mobile phones and the wall tablet, open `https://<your-ha-domain>/voip-stack-popup`, select that device's station, enable **Receive call popups on this device**, and grant microphone permission.

### 4. Android Tips (Echo & Background Ringing)

- **Tablet Wake (`fully_kiosk`):** Install the Home Assistant `fully_kiosk` integration so incoming calls wake the screen (`voip_intercom_wake_wall_tablet`). In Fully Kiosk Browser, enable **Power Settings → Prevent from Sleep while Screen Off** and **Web Content Settings → Autoplay Audio**.
- **Mobile Background Calls:** The browser WebAudio `AudioWorklet` cannot ring when HA Companion is closed (and doesn't feed Android's hardware AEC reference). Combine the high-priority `voip_stack.call_received` push automation (`channel: intercom`, `ttl: 0`, `priority: high`) with `/?voip_answer=1`, or register a native Android SIP client (such as Linphone on `<HA_IP>:5060` UDP with `PCMU`/`PCMA`) for hardware AEC and native incoming rings.

---

## Automated Dev & Verification Loop

```bash
# Capture the BOX-3 LVGL screen to tools/out/screen.jpg
./tools/screenshot.sh s3-box-office.local -o tools/out/screen.jpg

# Inject a logical touch tap on the contact card
./tools/tap.py 160 88 --host s3-box-office.local

# Bidirectional SIP audio test via baresip (direct LAN peer mode)
./tools/sip_selftest/call_box.sh s3-box-office.local --hold 6 --direction mac_to_esp
./tools/sip_selftest/call_box.sh s3-box-office.local --hold 5 --direction esp_to_mac

# Registered PBX audio test through Home Assistant VoIP Stack
./tools/sip_selftest/call_box.sh s3-box-office.local --hold 6 --direction mac_to_esp \
  --register --registrar homeassistant.local --user <SIP_USER> --password <SIP_PASS> --dial 101
```

---

## Credits

Built on [`n-IA-hane/esphome-intercom`](https://github.com/n-IA-hane/esphome-intercom) (`esphome-voip-stack`, `esphome-audio-stack`, `esphome-screenshot`) and the VoIP Stack Home Assistant integration.
