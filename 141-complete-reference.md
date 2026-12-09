# 141 — Complete System, Models, Hardware & Architecture Report

> **Project:** 141 — Multimodal Edge AI Assistive Companion (MakerSpark ’26 · Track: *HealthTech – Beyond Boundaries*)  
> **Platform:** Arduino UNO Q (Qualcomm QRB2210 Linux MPU, 4 GB RAM / 32 GB eMMC + STM32U585 Real-Time MCU)  
> **Client:** Smartphone / Laptop Browser (Camera, Microphone, Speaker, Hash-Routed Web UI)  
> **Operating Principle:** 100% offline local AI inference & safety monitoring on UNO Q (optional Telegram alerts over Wi-Fi when configured).

---

## 1. Executive Summary & Dual-Processor Architecture

**141** is an offline, multimodal assistive companion for individuals with visual, speech, and mobility impairments. It combines real-time computer vision, local speech recognition, scene/OCR understanding, fragmented-speech (AAC) reconstruction, physical distance/fall sensing, and multi-destination audio output (phone speaker + Bluetooth TWS).

```text
┌─────────────────────────────┐         Local Wi-Fi / USB         ┌───────────────────────────────────────────┐
│     Smartphone / Browser    │ ◄──── HTTPS :8443 (Caddy) ──────► │       Arduino UNO Q (Linux QRB2210)       │
│  - MediaDevices Camera      │ ◄──── POST /api/detect (JPEG) ──► │  - App Lab WebUI / FastAPI (:7000)        │
│  - AudioWorklet (16kHz PCM) │ ◄──── WS /ws/audio (JSON+PCM/WAV) │  - Edge Impulse (arduino:object_detection)│
│  - Web Audio / HTML5 Audio  │                                   │  - Whisper Small.en Q5_1 (pywhispercpp)   │
│  - 5-Tab Hash-Routed UI     │         PipeWire / BlueZ          │  - Qwen 3.5 0.8B Q4_0 (arduino:llm)       │
└─────────────────────────────┘   ┌───────────────────────────►   │  - Cactus 4.3.1 (Mirage VLM + Needle 3)   │
                                  │     Bluetooth TWS Earbuds     │  - eSpeak NG / Piper TTS + SpeechQueue    │
                                  └───────────────────────────    │  - TelegramNotifier (optional Wi-Fi)      │
                                                                  └─────────────────────▲─────────────────────┘
                                                                                        │ Arduino_RouterBridge
                                                                  ┌─────────────────────▼─────────────────────┐
                                                                  │      Arduino UNO Q (STM32U585 MCU)        │
                                                                  │  - IMU (MPU6050/BMI160/ICM20948/LSM6DS)   │
                                                                  │  - VL53L0X ToF Distance (D20/D21 I2C)     │
                                                                  │  - L298N Vibration Motor (D8/D9)          │
                                                                  └───────────────────────────────────────────┘
```

---

## 2. Complete AI & ML Model Inventory

| Subsystem | Model / Engine | Runtime / SDK | Exact Artifact / Identifier | Parameters, Limits & Behavior |
| :--- | :--- | :--- | :--- | :--- |
| **Continuous Object Detection** | **Edge Impulse** (YOLOX-Nano default; MobileNet SSD / FOMO alternatives) | `arduino:object_detection` (`ObjectDetection`) | App Lab brick | `POST /api/detect`; `confidence=0.5` backend floor; `60%` default UI stability threshold (`50–95%` configurable); `<= 640 px` longest edge, `<= 256 KiB` JPEG. |
| **Scene Understanding & OCR** | **Mirage** (Cactus VLM) | Cactus Compute `4.3.1` (`libcactus.so`) | `runtime/cactus/mirage.cact` | `language="en"`, `max_tokens=256`; Scene mode (`sections=["scene","objects","relations"]`, `max_objects=8`); OCR mode (`sections=["text"]`, `text_conf=0.22`). |
| **Speech-to-Text (STT)** | **Whisper Small English (`Q5_1`)** | `pywhispercpp==1.5.1` (`whisper.cpp`) | `runtime/models/ggml-small.en-q5_1.bin` | 16 kHz mono Int16 PCM; `beam_size=5`, `n_threads=4`, `no_context=True`; max `30 s` utterance (`960,000` bytes); `160 ms` trailing zero-pad; optional auto-VAD (`RMS >= 450`, `450 ms` speech, `1200 ms` silence). *(PRD originally specified Vosk Small English; implementation uses Whisper Small.en Q5_1).* |
| **Primary Reasoning & LYS AAC** | **Qwen 3.5 0.8B (`Q4_0`)** | `arduino:llm` (`llamacpp-models-runner`) | `llamacpp:Qwen3.5-0.8B-Q4_0` | `LLAMA_ARG_CTX_SIZE=2048`; `enable_thinking=False`; `with_memory(4)`; `max_tokens=64` (chat streaming, `temp=0.5–0.6`) / `96` (LYS JSON, `temp=0.2`); token count via `http://llamacpp-models-runner:9999/tokenize`. |
| **Tool Routing (Fallback)** | **Needle 3** | Cactus Compute `4.3.1` (`libcactus.so`) | `runtime/cactus/needle3.cact` | `stateless=True`, `auto_date=False`, `max_new_tokens=128`; routes 8 strict JSON-schema tools when Cactus fallback is selected or Qwen is bypassed. |
| **Text-to-Speech (Primary)** | **eSpeak NG** | Debian Trixie ARM64 `.deb` packages | `runtime/espeak/usr/bin/espeak-ng` | Voice `en-us`; speed `100–260` wpm (default `160`); volume `0–100%` (default `85%`); `8 s` subprocess timeout. |
| **Text-to-Speech (Optional)** | **Piper TTS** | `piper-tts==1.9.0` (`runtime/piper/venv`) | `en_GB-jenny_dioco-medium.onnx` | Used automatically for non-urgent utterances (`Priority > WARNING`) when installed; `--length-scale 160/speed`; `18 s` timeout with automatic eSpeak NG fallback. |
| **Personalized Speech CNN** | **Edge Impulse Audio CNN** *(Planned in PRD FR-07)* | Edge Impulse MFCC/MFE + CNN | Not yet in `vision/` | PRD target classes: `WATER`, `FOOD`, `HELP`, `YES`, `NO`, `STOP`, `UNKNOWN`, `NOISE`. Currently fulfilled by Whisper Small.en + Qwen LYS reconstruction + deterministic `PHRASES`. |

### Offline & Telemetry Safeguards (`cactus_runtime.py`)
`CactusRuntime` sets `CACTUS_LIB_PATH`, `CACTUS_TELEMETRY=0`, `HF_HUB_DISABLE_TELEMETRY=1`, `HF_HUB_OFFLINE=1`, and `cactus.set_threads(2)` so no weights or telemetry leave the device.

---

## 3. Vision & Spatial Awareness Pipeline (`vision/python/context.py`, `vision/assets/app.js`)

1. **Browser Capture (`app.js`)**:
   - Captures video frames every `500 ms` (~2 FPS target), scales longest edge to `<= 640 px`, encodes JPEG at **72% quality**, and `POST`s to `/api/detect` with a `10 s` timeout.
   - Renders `#b9edca` bounding boxes and confidence labels on `#output` canvas, plus rolling 5-frame FPS and inference latency.
2. **Backend Inference (`main.py`)**:
   - Validates `image/jpeg`, `<= 256 KiB`, `<= 640 px`, and acquires a non-blocking `inference_lock` (returns `429` if busy).
   - Runs `ObjectDetection().detect(jpeg, image_type="jpeg", confidence=0.5)`.
3. **Spatial Thirds & Stability (`context.py`)**:
   - Maps horizontal box center `(left + right) / (2 * width)` to `left` (`< 1/3`), `center` (`1/3..2/3`), or `right` (`>= 2/3`).
   - `VisionContext.stable(threshold)` requires the same `(label, position)` to appear in **two consecutive frames** within `FRESH_SECONDS = 3` seconds, both at or above the user's confidence threshold.
   - `Announcements` enforces a `10 s` cooldown (`ANNOUNCEMENT_COOLDOWN = 10`) per label and caps spoken lists at 4 objects.
4. **Deterministic Voice Commands (`interpret()`)**:
   - `"What can you see?"` / `"What do you see?"` → all stable objects.
   - `"What is in front of me?"` / `"What is on my left?"` / `"What is on my right?"` → filtered by third.
   - `"Is there a person?"` / `"Is there a bottle?"` → locate specific class.
   - `"Repeat"` / `"Repeat that"` / `"Say that again"` → replay last spoken text.
   - `"Stop"` / `"Stop speaking"` / `"Stop talking"` → cancel active & queued speech.

---

## 4. Reasoning, Tool Routing & LYS Communication (`assistant.py`, `prompt_builder.py`, `prompts/`)

### Mode & Model Routing (`audio.py`, `assistant.py`)
- **Assistant Mode (`/#assistant`)**:
  - **Qwen 3.5 0.8B (`qwen`, default)**: Streams answers using `core.txt` + `assistant.txt` + compact JSON context (`objects`, `distance_mm`, `moving`, `fall_detected`, `recent_context`). Visual/sensor keywords (`scene`, `camera`, `see`, `visible`, `read text`, `ocr`, `color`, `where is`, `distance`, `how far`, `fall`, `motion`) or `"Use Mirage"` route directly to deterministic handlers / Mirage.
  - **Cactus Fallback (`cactus`)**: Routes through **Needle 3** (`needle3.cact`) with 8 tools: `current_detections`, `describe_scene`, `read_visible_text`, `locate_object`, `distance_measurement`, `motion_status`, `communication_assistance`, and `speak_response`.
- **Awareness Mode (`/#awareness`)**:
  - Uses `core.txt` + `awareness.txt` and optional continuous object announcements (`auto-announce`).
- **Communication Mode (`/#communication`, LYS Speech Reconstruction)**:
  - `PromptBuilder` combines `core.txt` + `communication.txt` (or `clarification.txt` during follow-up) + 4 few-shot examples from `examples.json`.
  - **Qwen 3.5 0.8B** returns strict JSON parsed by `parse_lys_json()`:
    - `propose`: populates editable `#draft` confirmation box; **never speaks without explicit user confirmation** (`Confirm & Speak` or saying `"confirm"`/`"yes"`).
    - `clarify`: speaks a short follow-up question and saves `pending_clarification`.
    - `retry`: asks user to repeat.
  - Deterministic fallback (`communication_draft()`) handles `"another one"`, `"I need that"` (when 1 unique object is visible), and `water`/`food`/`help`/`restroom` aliases if Qwen fails.

---

## 5. Audio Capture, STT Diagnostics, Priority Queue & Bluetooth Output

### Browser Audio Capture (`pcm-worklet.js`)
- `PcmCapture` (`AudioWorkletProcessor`) resamples browser audio (`sampleRate` → `16,000 Hz`) via fractional sample accumulation, quantizes to little-endian signed `Int16`, and streams **1,280-byte chunks** (640 samples = **40 ms**) over `WS /ws/audio`.

### Whisper Signal Diagnostics (`recognition.py`)
Every utterance is analyzed by `analyze_pcm()`:
- Computes `duration_ms`, `rms_dbfs`, `peak_dbfs`, `clipped_samples`, `clipping_pct`, and `dc_offset`.
- Flags clipping (`>= 1.0%`) or very quiet input (`< -45.0 dBFS`); rejects utterances `< 150 ms` or `< -55.0 dBFS`.

### Speech Priority Queue (`speech.py`, capacity = 6)
| Priority | Level | Source | Preemption & Listening Behavior |
| :--- | :--- | :--- | :--- |
| `0` | `FALL` | IMU fall alert | Interrupts active speech (`stop_audio`) and pauses mic. |
| `1` | `PROXIMITY` | ToF `< 300 mm` (hyst. `360 mm`) | Interrupts lower-priority speech. |
| `2` | `WARNING` | ToF `< 600 mm` (hyst. `660 mm`) | Speaks even while mic is listening. |
| `3` | `USER` | Assistant / confirmed AAC / TTS | Deferred while mic is listening. |
| `4` | `ANNOUNCEMENT` | Auto object announcements | Deduplicated; deferred while mic is listening. |

### Multi-Device Audio Routing & Bluetooth (`audio_output.py`, `bt_daemon.py`, `bluetooth.js`)
- `AudioOutputManager` communicates with host-side `bt_daemon.py` (BlueZ D-Bus + PipeWire) over Unix socket `runtime/bt/bt.sock`.
- Supports `output_mode`: `"phone"`, `"bluetooth"` (played via `pw-play --target <bluez_sink>`), or `"both"` (parallel phone + TWS playback).
- Configurable fallback when TWS disconnects: `fallback_mode` (`phone`, `wait`, `notify`), `private_fallback` (hold private speech on disconnect), and `safety_fallback` (route `FALL`/`PROXIMITY` to phone speaker).

---

## 6. Hardware Wiring, MCU Firmware, Safety & Telegram (`sketch.ino`, `safety.py`, `telegram_notifier.py`)

### Arduino UNO Q Wiring (3.3V MCU GPIO)
| Component | Classic Uno | UNO Q | Notes |
| :--- | :--- | :--- | :--- |
| **IMU SDA / SCL** | `A4` / `A5` | `D20` / `D21` | Hardware `Wire` (3.3V I2C pull-ups ONLY; `Wire1` Qwiic is separate) |
| **VL53L0X SDA / SCL** | `A4` / `A5` | `D20` / `D21` | Shared `Wire` bus |
| **L298N IN1 / IN2** | `D8` / `D9` | `D8` / `D9` | External motor supply; common `GND`; never connect L298N 5V to UNO Q 3.3V/GPIO |

*(Full 10-point 3.3V safety checklist and step-by-step hardware test sequence in [docs/uno-q-hardware-telegram.md](file:///d:/WORK/hackathon/makerspark/docs/uno-q-hardware-telegram.md).)*

### MCU Firmware (`vision/sketch/sketch.ino`)
- Auto-detects `MPU6050`, `BMI160`, `ICM20948`, or `LSM6DS` at `0x68`/`0x69` (50 Hz polling).
- Fall detection state machine: `FALL_IMPACT_G = 2.30 g`, `FALL_TILT_DEG = 55.0°`, `CONFIRM_WAIT_MS = 1500 ms`, `ALERT_COOLDOWN_MS = 3000 ms`.
- `VL53L0X` continuous ranging (20 Hz): `OFFSET_MM = 65 mm`, `THRESHOLD_MM = 1000 mm`, drives `D8`/`D9` vibration motor.
- Waits for `Bridge.call("linux_started")`, provides `get_status` and `recalibrate_imu`, and emits `report_141_tof` (~150 ms), `report_141_motion` (~300 ms), and `on_fall_alert(impact_g, tilt_deg, dist_mm)`.

### Python Sensor Context (`safety.py`)
- `report_141_distance_mm` / `report_141_tof`: 5-sample median filter (`>= 3` samples), 2-sample level confirmation, `MAX_AGE = 3.0 s`, hysteresis (`300/360 mm` critical, `600/660 mm` proximity).
- `report_141_motion` / `report_141_imu`: supports either MCU boolean fall status or raw IMU `FallDetector` (`>= 2.5 g`, `> 45°` tilt, `>= 2 s` stillness, `>= 1 s` recovery).

### Telegram Bot (`telegram_notifier.py`)
- Reads `TELEGRAM_BOT_TOKEN` & `TELEGRAM_CHAT_ID` from environment variables or `runtime/telegram.json` (never hardcoded in source).
- Sends startup notice, fall alerts (`on_fall_alert` also updates `sensors.motion(False, True)`), and polls every `2.0 s` for `/ping`, `/status`, `/calibrate`, and `/test`.

---

## 7. APIs, WebSocket Protocol & UI Workspace

### HTTP Endpoints
| Endpoint | Method | Purpose |
| :--- | :--- | :--- |
| `/api/detect` | `POST` | Edge Impulse object detection on `image/jpeg` (`<= 256 KiB`, `<= 640 px`) |
| `/api/diagnostics/status` | `GET` | Hostname, uptime, free disk, thermal zones, WS clients, Whisper/sensor/alert state |
| `/api/diagnostics/whisper` | `POST` | Offline STT test on mono 16 kHz PCM16 WAV (`<= 30 s`) + signal diagnostics |
| `/api/diagnostics/tts` | `POST` | Synthesize text (`<= 240` chars) to `audio/wav` + `X-Synthesis-Ms` |
| `/api/diagnostics/qwen` | `POST` | Stream Qwen 3.5 0.8B NDJSON (`chunk`, `output`, `output_tokens`, `first_token_ms`, `tokens_per_second`) |
| `/api/diagnostics/mirage` | `POST` | Run Mirage scene/object/relation analysis on JPEG or latest frame |
| `/api/diagnostics/ocr` | `POST` | Run Mirage OCR on JPEG or latest frame |
| `/api/diagnostics/lys` | `POST` | Test LYS communication JSON reconstruction without speaking |
| `/api/diagnostics/needle` | `POST` | Test Needle 3 tool calling + schema validation |
| `/api/bluetooth/*` | `GET`/`POST` | Bluetooth adapter/device `status`, `config`, `pair`, `connect`, `disconnect`, `forget` |

### WebSocket (`WS /ws/audio`)
- Up to **3 concurrent clients** (same-origin enforced) and **1 active Whisper stream**.
- **Client → Server:** `listen`, `finish`, `cancel_listen`, `ask`, `confirm`, `regenerate`, `settings`, `speak`, `repeat`, `stop`, `played`, plus binary PCM16 frames (`<= 3200 bytes`).
- **Server → Client:** `ready`, `listening`, `partial`, `final`, `listen_error`, `llm_start`, `llm_chunk`, `llm_done`, `latency_total`, `response`, `confirmation`, `clarification`, `vision_details`, `speech` (+ binary WAV), `stop_audio`, `safety_alert`, `audio_routing`, `resources` (every 3s), `error`.

### Web UI (`index.html`, `workspace.js`)
- 5 hash-routed tabs: `/#assistant`, `/#communication`, `/#awareness`, `/#diagnostics`, `/#settings`.
- Accessibility: themes (`auto`, `light`, `dark`, `contrast`), text scaling (`100%`, `115%`, `130%`), 6 quick communication phrases, 50-item conversation history, and **Run All** (13 diagnostic checks with JSON export).

---

## 8. Networking, Provisioning & Repository Map

### Local HTTPS, mDNS & Host Services (`setup-*.sh`, `network/`)
- `setup-audio.sh`: Extracts ARM64 `espeak-ng` + libs from Debian Trixie into `runtime/espeak/`.
- `setup-cactus.sh`: Downloads `libcactus.so` + `needle3.cact`, `whistle.cact`, `mirage.cact` into `runtime/cactus/`.
- `setup-voice.sh`: Optional Piper TTS (`piper-tts==1.9.0` + `en_GB-jenny_dioco-medium.onnx`).
- `setup-phone.sh`: Creates local Root CA (`141-local-ca.crt`), SAN cert (`<host>.local` + `wlan0` IP), runs **Caddy 2.10-alpine** on `:8443` → `127.0.0.1:7000` with `Permissions-Policy: camera=(self), microphone=(self)`, and installs `141-phone-mdns.service` (`network/advertise.py`).
- `setup-bt.sh`: Installs `141-bt-service.service` (`network/bt_daemon.py`) for BlueZ + PipeWire audio routing.

### Deploy & Run Commands on UNO Q
```sh
adb shell 'mkdir -p ~/ArduinoApps/141-vision'
adb push vision/app.yaml vision/assets vision/python vision/prompts vision/sketch /home/arduino/ArduinoApps/141-vision/
adb shell 'cd ~/ArduinoApps/141-vision && sh setup-audio.sh'
adb shell 'arduino-app-cli app start user:141-vision'
adb shell 'cd ~/ArduinoApps/141-vision && sh setup-cactus.sh'
adb forward tcp:7000 tcp:7000
```
*(Offline startup after provisioning: `arduino-app-cli app start user:141-vision --no-prepare`.)*

---

## 9. Verified Status & Pending Verification

- **Verified / Smoke-Tested:** Edge Impulse JPEG detection (`POST /api/detect`), Qwen 3.5 0.8B streaming, LYS draft proposal, eSpeak NG WAV synthesis, `telegram_notifier.py` syntax & unit check (`py_compile` + `on_fall_alert` + `format_status_reply`).
- **Pending On-Device Verification:** Compiling & flashing `vision/sketch/sketch.ino` to UNO Q MCU, physical 3.3V I2C wiring + ToF/IMU/L298N step-by-step tests, live `Bridge` RPCs + Telegram bot with credentials, offline Whisper diagnostic run, and physical Android HTTPS (`https://141.local:8443`) browser test.
