# 141 Vision and Offline Audio

The browser captures camera frames and 16 kHz mono PCM16 audio. Arduino UNO Q runs Edge Impulse object detection, Whistle speech recognition, Mirage image analysis, Needle 3 tool routing, and eSpeak NG speech synthesis. The existing App Lab Web UI serves the browser, detections, and WAV audio on one local port.

## Install and run on UNO Q

The commands below assume USB is connected and Arduino's `adb` is on the laptop PATH. Keep the existing app directory when upgrading.

```sh
adb shell 'mkdir -p ~/ArduinoApps/141-vision'
adb push vision/app.yaml vision/assets vision/python vision/setup-audio.sh vision/setup-cactus.sh /home/arduino/ArduinoApps/141-vision/
adb shell 'cd ~/ArduinoApps/141-vision && sh setup-audio.sh'
adb shell 'arduino-app-cli app start user:141-vision'
adb shell 'cd ~/ArduinoApps/141-vision && sh setup-cactus.sh'
adb forward tcp:7000 tcp:7000
```

Stop any other App Lab app first. `setup-audio.sh` provisions ARM64 eSpeak NG under `runtime/espeak/` using `ghcr.io/arduino/app-bricks/python-apps-base:0.13.2`. Pull that image on a fresh board, or pass the installed Trixie App Lab image as the script's first argument. App Lab installs `cactus-compute==4.3.1`. `setup-cactus.sh` fetches the prebuilt Cortex-compatible Linux ARM64 library and the three `.cact` archives into `runtime/cactus/`. Provisioning needs internet access. Inference opens explicit local files, sets `CACTUS_TELEMETRY=0` and `HF_HUB_OFFLINE=1`, and uses the local Cactus APIs. A provisioned app can be started with `arduino-app-cli app start user:141-vision --no-prepare`. [Arduino App Lab app structure](https://docs.arduino.cc/software/app-lab/apps/about-apps) · [Cactus Python API](https://www.cactuscompute.com/blog/needle-python-docs) · [Debian eSpeak NG](https://packages.debian.org/trixie/espeak-ng)

Open [http://localhost:7000/](http://localhost:7000/). Use **Start camera**, then type a request into **Ask 141** or use **Start microphone** and **Stop microphone**. Ask to describe a scene, read visible Latin-script text, or locate an object. Use **Confirm** to speak a communication draft, or **Discard** to cancel it. **Speak** continues to play user-entered text directly through eSpeak NG. A phone needs a trusted HTTPS origin for camera and microphone permissions.

The announcement toggle is off by default. Announcements use a 60% confidence threshold, two consecutive observations and a 10-second cooldown per object type. Positions come from the left, center and right thirds of the camera image. Commands use a camera result no more than three seconds old. Supported requests include “What can you see?”, “What is in front of me?”, “Is there a person?”, “Is there a bottle?”, “What is on my left?”, “What is on my right?”, “Repeat” and “Stop speaking”. If playback is underway, use the on-screen **Stop** control before starting the microphone. The app defers queued speech until microphone recognition ends.

## Local API

| Interface | Request | Response |
| --- | --- | --- |
| `POST /api/detect` | Raw `image/jpeg` body, at most 256 KiB with a longest edge of 640 px | Frame dimensions, inference milliseconds, and class names, confidence percentages and `xyxy` pixel boxes |
| `WS /ws/audio` | JSON control messages and little-endian mono PCM16 sampled at 16,000 Hz | JSON status, `partial` and `final` transcriptions, assistant text, metrics and WAV binary messages |

WebSocket messages use a `type` field. Send `listen` and wait for `listening` before sending PCM chunks. Send `finish` to finalize recognition or `cancel_listen` to discard it. Send `speak` with `text`, or use `stop` and `repeat`. `settings` accepts `auto`, `muted`, `speed` (100–260 words per minute), `volume` (0–100), and `confidence` (50–95 percent). A `speech` message includes `text`, synthesis `ms` and `sequence`, followed by one binary WAV message. Send `played` with that `sequence` when playback ends or is interrupted.

Send `ask` with `text` to use the same assistant from typed input. The server can return `vision_details` with Mirage's structured observations and `confirmation` with a draft. Only `confirm` with `approved: true` sends a draft to speech. The app permits three audio sessions and one active Whistle stream. It caps utterances at 30 seconds and each speech queue at six items. Edge Impulse remains the continuous vision pipeline. Mirage runs on a recent camera frame when a request needs it.

## Arduino Bridge sensor contract

The App Lab Python process registers `report_141_distance_mm(millimeters)` and `report_141_motion(moving, possible_fall)` with Arduino Bridge. The tools report unavailable until firmware sends a recent reading. A reported possible fall or a measured distance below 300 mm produces a deterministic prototype alert. Neither Needle nor Mirage supplies these readings or decides whether to trigger an alert. The threshold is a demo setting and the sensor path requires hardware verification.
