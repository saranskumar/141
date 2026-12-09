# 141 — Complete System, Models & Architecture Reference

> **Project:** 141 — Multimodal Edge AI Assistive Companion (MakerSpark ’26, Track: HealthTech – Beyond Boundaries)  
> **Hardware:** Arduino UNO Q (4 GB RAM / 32 GB eMMC) + Smartphone (Camera, Mic, Speaker, Browser UI)  
> **Core Principle:** 100% offline local AI inference on UNO Q with zero cloud dependencies at runtime.

---

## 1. System Architecture Overview

141 is an offline, multimodal assistive companion for individuals with visual, speech, and mobility impairments. It splits workloads across Arduino UNO Q's dual-processor architecture and a smartphone browser:

| Component | Processor / Device | Role |
| :--- | :--- | :--- |
| **Smartphone Browser** | Client (iOS / Android / Laptop) | Captures camera frames (JPEG) & mic audio (16 kHz mono PCM16), renders UI, plays synthesized WAV speech. |
| **Linux MPU (Qualcomm QRB2210)** | Arduino UNO Q (`app.yaml`) | Runs App Lab WebUI / FastAPI, Edge Impulse vision, Whisper STT, Qwen 3.5 LLM, Cactus (Mirage + Needle 3), eSpeak NG / Piper TTS, and event/priority orchestration. |
| **Real-Time MCU (STM32U585)** | Arduino UNO Q | Samples ToF (distance) and IMU (acceleration + gyro) sensors and forwards readings over **Arduino Bridge**. |

---

## 2. Complete AI & ML Model Inventory

Every model used or planned in the repository, its exact runtime, file/brick, and configuration:

| Capability | Model / Engine | Runtime / Package | Artifact / Identifier | Key Config & Limits |
| :--- | :--- | :--- | :--- | :--- |
| **Object Detection** | **Edge Impulse** (YOLOX-Nano default; MobileNet SSD / FOMO alternatives) | Arduino `arduino:object_detection` brick (`ObjectDetection`) | Configured by App Lab brick | `POST /api/detect`; confidence `0.5` (backend), `60%` default UI announcement threshold; `<= 640 px` edge, `<= 256 KiB` JPEG. |
| **Scene Analysis & OCR** | **Mirage** (Cactus Vision-Language Model) | Cactus Compute SDK `4.3.1` (`libcactus.so`) | `runtime/cactus/mirage.cact` | `max_tokens=256`; Scene mode (`scene`, `objects`, `relations`, `max_objects=8`); OCR mode (`text`, `text_conf=0.22`). |
| **Speech-to-Text (STT)** | **Whisper Small English (`Q5_1`)** | `pywhispercpp==1.5.1` (`whisper.cpp`) | `runtime/models/ggml-small.en-q5_1.bin` | 16 kHz mono Int16 PCM; `beam_size=5`; `n_threads=4`; max 30s utterance; optional auto-VAD (`RMS >= 450`, `450ms` speech, `1200ms` silence). *(PRD originally listed Vosk Small English; implementation uses Whisper Small.en Q5_1).* |
| **Primary LLM & AAC Reconstruction** | **Qwen 3.5 0.8B (`Q4_0`)** | Arduino `arduino:llm` brick (`llamacpp-models-runner`) | `llamacpp:Qwen3.5-0.8B-Q4_0` | `LLAMA_ARG_CTX_SIZE=2048`; `max_tokens=64` (chat) / `96` (LYS JSON); thinking disabled (`enable_thinking=False`); memory window `4`; token counting via `:9999/tokenize`. |
| **Tool Routing (Fallback)** | **Needle 3** | Cactus Compute SDK `4.3.1` (`libcactus.so`) | `runtime/cactus/needle3.cact` | `stateless=True`, `auto_date=False`, `max_new_tokens=128`; routes 8 deterministic tools when Qwen is bypassed or Cactus fallback is selected. |
| **Text-to-Speech (Primary)** | **eSpeak NG** | Debian Trixie ARM64 `.deb` packages | `runtime/espeak/usr/bin/espeak-ng` | Voice `en-us`; speed `100–260` wpm (default `160`); volume `0–100%` (default `85%`). |
| **Text-to-Speech (Optional)** | **Piper TTS** | `piper-tts==1.9.0` (in `runtime/piper/venv`) | `en_GB-jenny_dioco-medium.onnx` | Used for non-urgent speech (`Priority > WARNING`) if installed; falls back to eSpeak NG on error/timeout (`18s`). |
| **Personalized Speech AAC** | **Edge Impulse Audio CNN** *(Planned in PRD FR-07)* | Edge Impulse MFCC / MFE + CNN | Not yet in `vision/` | PRD target classes: `WATER`, `FOOD`, `HELP`, `YES`, `NO`, `STOP`, `UNKNOWN`, `NOISE`. Currently handled via Whisper + Qwen LYS + deterministic `PHRASES`. |

### Offline & Privacy Environment Flags
All Cactus and HuggingFace calls disable telemetry and force offline file loading:
- `CACTUS_TELEMETRY=0`
- `HF_HUB_DISABLE_TELEMETRY=1`
- `HF_HUB_OFFLINE=1`
- `CACTUS_LIB_PATH=/app/runtime/cactus/libcactus.so`
- `cactus.set_threads(2)`

---

## 3. Edge Impulse & Vision Pipeline (`main.py`, `context.py`)

1. **Frame Ingestion (`POST /api/detect`)**:
   - Accepts raw `image/jpeg` body (`<= 256 KiB`, longest edge `<= 640 px`).
   - Single-flight `inference_lock` returns HTTP `429` if UNO Q is already processing a frame.
   - Calls `ObjectDetection().detect(jpeg, image_type="jpeg", confidence=0.5)`.
2. **Spatial Mapping**:
   - Splits frame width into thirds: `left` (`< 1/3`), `center` (`1/3` to `2/3`), `right` (`>= 2/3`).
3. **Stability Filtering & Announcements**:
   - `VisionContext.stable(threshold)` requires an object `(label, position)` to appear in **two consecutive frames** within `FRESH_SECONDS = 3` seconds, both meeting the confidence threshold (`50–95%`, default `60%`).
   - `Announcements` enforces a `10`-second cooldown (`ANNOUNCEMENT_COOLDOWN = 10`) per object label and caps announcements at 4 objects per utterance.
4. **Deterministic Voice Commands (`interpret()` in `context.py`)**:
   - `"What can you see?"` / `"What do you see?"` → describe all stable objects.
   - `"What is in front of me?"` / `"What is on my left?"` / `"What is on my right?"` → filter by third.
   - `"Is there a person?"` / `"Is there a bottle?"` → locate specific label.
   - `"Repeat"` / `"Repeat that"` / `"Say that again"` → replay last spoken text.
   - `"Stop"` / `"Stop speaking"` / `"Stop talking"` → cancel active & queued speech.

---

## 4. Reasoning, Tool Routing & LYS Communication (`assistant.py`, `prompt_builder.py`, `prompts/`)

### Dual Reasoning Modes
The UI (`#assistant-model`) lets the user switch between:
- **Qwen 3.5 0.8B (`qwen`, default):** Handles general questions and awareness queries using compact JSON context (`objects`, `distance_mm`, `moving`, `fall_detected`, `recent_context`). Visual/sensor keywords (`scene`, `camera`, `see`, `visible`, `read text`, `ocr`, `color`, `where is`, `distance`, `how far`, `fall`, `motion`) or `"Use Mirage"` route directly to deterministic handlers / Mirage.
- **Cactus Fallback (`cactus`):** Uses **Needle 3** (`needle3.cact`) with 8 registered tools:
  1. `current_detections(position: any|center|left|right)`
  2. `describe_scene(question: string)` → calls **Mirage**
  3. `read_visible_text()` → calls **Mirage** OCR
  4. `locate_object(object_name: string)` → checks Edge Impulse first, falls back to **Mirage**
  5. `distance_measurement()` → reads ToF `SensorContext`
  6. `motion_status()` → reads IMU `SensorContext`
  7. `communication_assistance(need: water|food|help|restroom)` → drafts first-person request
  8. `speak_response(text: string)` → drafts verbatim spoken request (requires `"say..."` / `"speak..."` prefix)

### LYS (Communication Reconstruction) Pipeline
In **Communication Mode** (`/#communication`), fragmented or impaired speech is reconstructed into polite first-person sentences without inventing details:
1. `PromptBuilder` assembles `core.txt` + `communication.txt` (or `clarification.txt` if following up) + 4 few-shot examples from `examples.json`.
2. **Qwen 3.5 0.8B** outputs strict JSON parsed by `parse_lys_json()`:
   - `{"action": "propose", "message": "...", "requires_confirmation": true}` → populates editable `#draft` box; **never speaks until user clicks Confirm & Speak** (or says `"confirm"` / `"yes"`).
   - `{"action": "clarify", "message": "...", "requires_confirmation": false}` → speaks clarification question and stores `pending_clarification`.
   - `{"action": "retry", "message": "Could you repeat that?", "requires_confirmation": false}` → asks user to repeat.
3. Deterministic fallback (`communication_draft()`) handles `"another one"`, `"I need that"` (if 1 unique object is visible), and `water`/`food`/`help`/`restroom` aliases if Qwen fails.

---

## 5. Audio, Speech Priority Queue & Diagnostics (`recognition.py`, `speech.py`, `audio.py`)

### Speech Priority Queue (`SpeechQueue`, capacity = 6)
| Priority | Level | Trigger | Behavior |
| :--- | :--- | :--- | :--- |
| `0` | `FALL` | IMU possible fall | Interrupts active speech & pauses mic (`stop_audio`). |
| `1` | `PROXIMITY` | ToF `< 300 mm` (hysteresis `360 mm`) | Interrupts lower-priority speech. |
| `2` | `WARNING` | ToF `< 600 mm` (hysteresis `660 mm`) | Speaks even while listening. |
| `3` | `USER` | Assistant answers, confirmed AAC, direct TTS | Deferred while microphone is actively listening. |
| `4` | `ANNOUNCEMENT` | Auto object announcements | Deduplicated; deferred while listening. |

### Audio Signal Diagnostics (`analyze_pcm()`)
Every Whisper utterance returns signal telemetry: `duration_ms`, `rms_dbfs`, `peak_dbfs`, `clipped_samples`, `clipping_pct`, `dc_offset`, and warnings for clipping (`>= 1.0%`) or quiet input (`< -45.0 dBFS`). Utterances `< 150 ms` or `< -55.0 dBFS` are ignored.

---

## 6. Sensors, Hardware Wiring, Fall Detection & Telegram (`safety.py`, `sketch/sketch.ino`, `telegram_notifier.py`)

### UNO Q Hardware Wiring (3.3V MCU GPIO)
- **I2C (`Wire`):** `SDA = D20`, `SCL = D21` shared by IMU (`MPU6050`/`BMI160`/`ICM20948`/`LSM6DS`) and `VL53L0X` ToF. Verify 3.3V I2C pull-ups (never 5V).
- **Vibration Motor (L298N):** `IN1 = D8`, `IN2 = D9`, separate external motor supply, common `GND`.
- **MCU Firmware (`vision/sketch/sketch.ino`):** `FALL_IMPACT_G = 2.30 g`, `FALL_TILT_DEG = 55.0°`, `CONFIRM_WAIT_MS = 1500 ms`, `OFFSET_MM = 65 mm`, `THRESHOLD_MM = 1000 mm`. Provides `get_status` and `recalibrate_imu` over `Arduino_RouterBridge`, and calls `linux_started`, `report_141_tof`, `report_141_motion`, and `on_fall_alert`.

### Linux Bridge & Telegram Alerts (`telegram_notifier.py`)
- `main.py` registers `SensorContext` (`report_141_distance_mm`, `report_141_tof`, `report_141_motion`, `report_141_imu`) and `TelegramNotifier` (`linux_started`, `on_fall_alert`) on `Bridge`.
- **ToF filtering:** 5-sample median filter (`>= 3` samples), 2-sample level confirmation, `MAX_AGE = 3.0s`, hysteresis (`300/360 mm` critical, `600/660 mm` proximity).
- **Telegram Bot:** Configured via `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` or `runtime/telegram.json`. Sends startup notice, fall alerts, and supports `/ping`, `/status`, `/calibrate`, and `/test`.

*(See [docs/uno-q-hardware-telegram.md](docs/uno-q-hardware-telegram.md) for the full 3.3V safety checklist and wiring table.)*

---

## 7. APIs, WebSocket Protocol & UI Tabs

### HTTP Endpoints (`main.py`, `diagnostics.py`)
| Endpoint | Method | Payload | Response |
| :--- | :--- | :--- | :--- |
| `/api/detect` | `POST` | `image/jpeg` (`<= 256 KiB`, `<= 640 px`) | `width`, `height`, `inference_ms`, `detections` |
| `/api/diagnostics/status` | `GET` | — | Hostname, uptime, free storage, thermal zones, WS clients, Whisper/sensor status, active alerts |
| `/api/diagnostics/whisper` | `POST` | Mono 16 kHz PCM16 WAV (`<= 30s`) | `text`, `processing_ms`, `sample_rate`, PCM signal diagnostics |
| `/api/diagnostics/tts` | `POST` | Plain text (`<= 240 chars`) | `audio/wav` + `X-Synthesis-Ms` header |
| `/api/diagnostics/qwen` | `POST` | JSON `{text, context, preset}` | NDJSON stream (`chunk`, `output`, `output_tokens`, `first_token_ms`, `processing_ms`, `tokens_per_second`) |
| `/api/diagnostics/mirage` | `POST` | JPEG (or uses latest camera frame) | Mirage `vision` dict + `processing_ms` |
| `/api/diagnostics/ocr` | `POST` | JPEG (or uses latest camera frame) | Mirage OCR `text` + `processing_ms` |
| `/api/diagnostics/lys` | `POST` | Plain text (`<= 240 chars`) | LYS JSON (`confirmation` / `clarification` / `text`) + `llm_ms` |
| `/api/diagnostics/needle` | `POST` | Plain text (`<= 240 chars`) | Tool calls, argument validation, dispatched output |

### WebSocket (`WS /ws/audio`)
- Permits up to **3 concurrent clients** (same-origin checked) and **1 active Whisper microphone stream**.
- **Client → Server JSON (`type`):** `listen`, `finish`, `cancel_listen`, `ask` (`text`, `include_image`), `confirm` (`draft_id`, `approved`, `edited_text`), `regenerate`, `settings` (`mode`, `assistant_model`, `auto`, `auto_vad`, `speed`, `volume`, `confidence`, `muted`), `speak` (`text`), `repeat`, `stop`, `played` (`sequence`).
- **Client → Server Binary:** Little-endian mono 16 kHz PCM16 chunks (`<= 3200 bytes` / chunk).
- **Server → Client JSON (`type`):** `ready`, `listening`, `partial`, `final`, `listen_error`, `llm_start`, `llm_chunk`, `llm_done`, `latency_total`, `response`, `confirmation`, `clarification`, `vision_details`, `speech` (followed by 1 binary WAV frame), `stop_audio`, `safety_alert`, `resources` (every 3s: CPU%, RAM MiB, `sensors`, `whisper_loaded`), `error`.

### Web UI (`vision/assets/index.html`)
Single-page vanilla HTML/CSS/JS app with 5 hash-routed tabs (`/#assistant`, `/#communication`, `/#awareness`, `/#diagnostics`, `/#settings`), appearance themes (`auto`, `light`, `dark`, `contrast`), text scaling (`100%`, `115%`, `130%`), and a **Run All** diagnostics exporter.

---

## 8. Networking, HTTPS, mDNS & Bluetooth (`vision/network/`, `vision/setup-*.sh`)

- **Local HTTPS (`setup-phone.sh`)**: Generates a local Root CA (`141-local-ca.crt` in `~/.local/share/141-phone/`), issues a SAN certificate for `<hostname>.local`, `wlan0` IP, `localhost`, and `127.0.0.1`, and runs **Caddy `2.10-alpine`** (`141-phone-https`) on `:8443` proxying to `127.0.0.1:7000` with `Permissions-Policy: camera=(self), microphone=(self)`.
- **mDNS (`network/advertise.py`)**: Registers `141 Vision` (`_https._tcp` on port `8443`) on `wlan0` via Avahi D-Bus (`141-phone-mdns.service`).
- **Bluetooth Audio (`setup-bt.sh`, `network/bt_daemon.py`)**: Host-side BlueZ D-Bus + PipeWire manager (`141-bt-service.service`) exposing a Unix socket (`runtime/bt/bt.sock`) for Bluetooth audio sink routing and volume control.

---

## 9. Repository Structure & Setup Commands

```text
makerspark/
├── docs/
│   ├── 141-prd.md              # Full Product Requirements Document (MakerSpark '26)
│   ├── tech-stack.md           # Stack doc
│   ├── feature-map.md          # Feature map
│   ├── api-contracts.md        # API contracts
│   └── decisions.md            # Architectural decisions
├── vision/                     # Main Arduino App Lab application (141 Vision)
│   ├── app.yaml                # Bricks: web_ui, object_detection, llm (Qwen3.5-0.8B-Q4_0)
│   ├── README.md               # Install, API, Bridge contract & smoke-check notes
│   ├── setup-audio.sh          # Extracts ARM64 eSpeak NG into runtime/espeak/
│   ├── setup-cactus.sh         # Downloads libcactus.so + needle3, whistle, mirage .cact
│   ├── setup-voice.sh          # Optional Piper TTS (en_GB-jenny_dioco-medium.onnx)
│   ├── setup-phone.sh          # Local CA + Caddy HTTPS (:8443) + mDNS systemd service
│   ├── setup-bt.sh             # BlueZ + PipeWire systemd service
│   ├── assets/                 # Vanilla HTML/CSS/JS + AudioWorklet (pcm-worklet.js)
│   ├── network/                # advertise.py (Avahi mDNS), bt_daemon.py (BlueZ/PipeWire)
│   ├── prompts/                # core, assistant, awareness, communication, clarification, tools, examples.json
│   └── python/                 # main.py, audio.py, assistant.py, cactus_runtime.py, qwen_runtime.py,
│                               # recognition.py, speech.py, safety.py, context.py, prompt_builder.py, diagnostics.py
├── .project/
│   ├── uno-q-image-example/    # Reference Arduino object_detection example + sample assets
│   ├── cactus-fixtures/        # Test images (camera.jpg, ocr.jpg), check.cjs, hf-tree.json
│   ├── cactus-engine-upstream/ # Upstream Cactus Engine source/bindings reference
│   ├── cactus-upstream/        # Upstream Cactus reference
│   └── phone/                  # 141-local-ca.crt
├── context/makerspark-log.md   # Session activity log
└── rules/workspace.md          # Workspace rule overrides
```

### Provision & Run on UNO Q
```sh
adb shell 'mkdir -p ~/ArduinoApps/141-vision'
adb push vision/app.yaml vision/assets vision/python vision/prompts vision/setup-audio.sh vision/setup-cactus.sh /home/arduino/ArduinoApps/141-vision/
adb shell 'cd ~/ArduinoApps/141-vision && sh setup-audio.sh'
adb shell 'arduino-app-cli app start user:141-vision'
adb shell 'cd ~/ArduinoApps/141-vision && sh setup-cactus.sh'
adb forward tcp:7000 tcp:7000
```
*(After provisioning, start offline with `arduino-app-cli app start user:141-vision --no-prepare`.)*

---

## 10. Verified Status & Open Gaps

- **Smoke-tested on UNO Q:** Edge Impulse JPEG detection (`POST /api/detect`), Qwen 3.5 0.8B streaming, LYS draft proposal, and eSpeak NG WAV synthesis.
- **Pending / Unverified:**
  - Physical ToF & IMU wiring + MCU firmware calling `report_141_distance_mm` / `report_141_motion` / `report_141_tof` / `report_141_imu` (currently report unavailable).
  - Offline Whisper file diagnostic (`POST /api/diagnostics/whisper`) when mic lock is idle, plus recorded mic diagnostics.
  - Custom Edge Impulse personalized audio CNN model (FR-07; currently implemented via Whisper + Qwen LYS).
  - Physical Android browser verification over `https://141.local:8443` with `141-local-ca.crt` installed.
