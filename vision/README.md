# 141 Vision and Offline Audio

The laptop browser captures camera frames and 16 kHz mono PCM16 microphone audio. Arduino UNO Q runs the vision model, Vosk speech recognition, the command handler and eSpeak NG speech synthesis. The browser draws the returned boxes and plays the WAV from the board. The app reuses the App Lab Web UI and Object Detection Bricks and serves everything from one local port.

## Install and run on UNO Q

Copy `app.yaml`, `assets/`, `python/` and `setup-audio.sh` into `~/ArduinoApps/141-vision/` on the board. The following commands assume the board is connected over USB and Arduino's `adb` is on the laptop PATH. Keep the existing app directory if upgrading an installed copy.

```sh
adb shell 'mkdir -p ~/ArduinoApps/141-vision'
adb push vision/app.yaml vision/assets vision/python vision/setup-audio.sh /home/arduino/ArduinoApps/141-vision/
adb shell 'cd ~/ArduinoApps/141-vision && sh setup-audio.sh'
adb shell 'arduino-app-cli app start user:141-vision'
adb forward tcp:7000 tcp:7000
```

Stop any other running App Lab app first. The setup script extracts Debian ARM64 eSpeak NG and its libraries to `runtime/espeak/` using the App Lab Python image. It defaults to the Python image used on the test board (`ghcr.io/arduino/app-bricks/python-apps-base:0.13.2`). If that image has not been provisioned, pull it on the board first or pass your installed Debian Trixie App Lab base image as the first argument to `setup-audio.sh`. App Lab installs `vosk==0.3.45` from `python/requirements.txt` at first startup. The model lives at `runtime/models/vosk-model-small-en-us-0.15/`. First-time provisioning needs internet access. Subsequent runs can use `arduino-app-cli app start user:141-vision --no-prepare` with the provisioned container images and dependencies. [Arduino App Lab app structure](https://docs.arduino.cc/software/app-lab/apps/about-apps) · [Vosk ARM64 wheel](https://pypi.org/project/vosk/) · [Vosk models](https://alphacephei.com/vosk/models) · [Debian eSpeak NG](https://packages.debian.org/trixie/espeak-ng)

Open [http://localhost:7000/](http://localhost:7000/). Use **Speak** to test the supplied text, then **Start camera** for the detections. For push-to-talk, select **Start microphone**, wait for **Listening**, speak, and select **Stop microphone** to submit the command. The first microphone attempt loads Vosk. Browser permissions are required for the camera and microphone. A phone can use the same frontend and API once the board serves it from a trusted HTTPS origin.

The announcement toggle is off by default. Announcements use a 60% confidence threshold, two consecutive observations and a 10-second cooldown per object type. Positions come from the left, center and right thirds of the camera image. Commands use a camera result no more than three seconds old. Supported requests include “What can you see?”, “What is in front of me?”, “Is there a person?”, “Is there a bottle?”, “What is on my left?”, “What is on my right?”, “Repeat” and “Stop speaking”. If playback is underway, use the on-screen **Stop** control before starting the microphone. The app defers queued speech until microphone recognition ends.

## Local API

| Interface | Request | Response |
| --- | --- | --- |
| `POST /api/detect` | Raw `image/jpeg` body, at most 256 KiB with a longest edge of 640 px | Frame dimensions, inference milliseconds, and class names, confidence percentages and `xyxy` pixel boxes |
| `WS /ws/audio` | JSON control messages and little-endian mono PCM16 sampled at 16,000 Hz | JSON status, `partial` and `final` transcriptions, assistant text, metrics and WAV binary messages |

WebSocket messages use a `type` field. Send `listen` and wait for `listening` before sending PCM chunks. Send `finish` to finalize recognition or `cancel_listen` to discard it. Send `speak` with `text`, or use `stop` and `repeat`. `settings` accepts `auto`, `muted`, `speed` (100–260 words per minute), `volume` (0–100), and `confidence` (50–95 percent). A `speech` message includes `text`, synthesis `ms` and `sequence`, followed by one binary WAV message. Send `played` with that `sequence` when playback ends or is interrupted.

The app permits three audio sessions, caps each utterance at 30 seconds, and queues up to six speech items per session. The browser limits buffered outgoing microphone data. Vision uploads at most two frames per second with one request in flight. The queue reserves priority levels above user requests and announcements for future fall and proximity events.

## UNO Q test results

The browser played “Hello, I am 141” and displayed live and final transcripts from the laptop microphone. The microphone run picked up ambient audio. For repeatable recognition checks, the board received a recorded human speech sample and a synthesized command as PCM16 through the same WebSocket. The human sample's opening phrase was recognized correctly, with errors later in the sample. [Vosk test recording](https://github.com/alphacep/vosk-api/blob/master/python/example/test.wav)

With the UNO Q Wi-Fi disabled, internet access failed while the USB connection remained available. The board recognized “What can you see?”, used concurrent detections of a person from the sample photo, and returned “There is a person in front of you.” Automatic person announcements, duplicate suppression for the persistent detection, and microphone rejection during TTS playback were also checked in that run.

| Measurement | Result with board Wi-Fi disabled |
| --- | --- |
| Concurrent vision | 11 completed frames, 1.9 FPS, 481 ms mean inference |
| Manual speech generation | 120 ms |
| Voice-command recognition | 3,136 ms total recognizer processing |
| Command response synthesis | 108 ms |
| Board resource sample | 42.3% CPU, 788 MiB RAM used out of 3,667 MiB |

The physical bottle-to-webcam demo and smartphone browser setup remain to be verified. The app gates microphone recognition during its own playback. Ambient noise and other applications' audio can still affect recognition.
