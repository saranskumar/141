# **Product Requirements Document — VOX**

**Project:** VOX — Multimodal Edge AI Assistive Companion\
**Event:** MakerSpark ’26\
**Track:** HealthTech – Beyond Boundaries\
**Problem statement:** Assistive Technology for Independence and Inclusion\
**Development duration:** 4 hours\
**Platform:** Arduino UNO Q — 4 GB RAM / 32 GB eMMC\
**Core technology:** Edge Impulse, offline multimodal AI\
**Version:** Hackathon MVP v1.0

# **1. Product overview**

VOX is an offline, multimodal assistive companion designed to help individuals with visual, speech and mobility impairments interact with their surroundings, communicate their needs and receive safety alerts.

The system combines computer vision, speech recognition, distance measurement, motion sensing and contextual intelligence into a unified assistive platform.

Arduino UNO Q acts as the central processing device. A smartphone provides camera, microphone, speaker and user interface capabilities through a locally hosted web application.

All AI inference and decision-making take place on UNO Q without requiring an internet connection during operation.

## **2. Product objectives**

- Improve environmental awareness through spoken object descriptions.
- Assist communication through personalized speech recognition.
- Enable voice-based interaction with the surrounding environment.
- Provide proximity warnings and possible fall alerts.
- Combine multiple sensory inputs into context-aware responses.
- Maintain privacy through fully local processing.
- Operate without dependence on cloud services or expensive specialized hardware.

## **3. Scope**

In scope

- Object detection
- Distance measurement
- Fall detection
- Speech-to-text
- Text-to-speech
- Personalized speech recognition
- Contextual intelligence
- Custom wireless camera
- Local web application
- mDNS discovery
- Offline inference

Out of scope

- USB HID emulation
- Keyboard or mouse control
- Cloud AI APIs
- External device control
- GPS navigation
- Emergency SMS
- Unrestricted lip reading
- Medical diagnosis
- Complex mobile applications
- Large model training

# **4. System architecture**

## **Smartphone**

Custom local web application

Camera

Mic

Speaker

UI

Capture, transmission and presentation only

**Local Wi-Fi**

HTTPS · WSS · mDNS

# **Arduino UNO Q**

**Qualcomm QRB2210 — Linux MPU**

FastAPI server + communication manager

**Vision engine**

Edge Impulse

**Speech recognition**

Vosk

**Personalized audio**

Edge Impulse CNN

**Speech synthesis**

eSpeak NG

**Multimodal intelligence engine**

Sensor fusion · Context · Intent · Memory

**Priority-based response manager**

**Arduino Bridge**

**STM32U585 — Real-time MCU**

**Distance engine**

Filtering + proximity

**Motion engine**

Fall detection

**ToF sensor**

Distance

**IMU sensor**

Acceleration + rotation

Fully local AI inference

# **5. Hardware requirements**

| Component          | Purpose                   | Interface                       |
| ------------------ | ------------------------- | ------------------------------- |
| Arduino UNO Q 4 GB | Central processing        | —                               |
| Smartphone         | Camera, mic, speaker, UI  | Wi-Fi                           |
| ToF sensor         | Obstacle distance         | I2C, assuming compatible module |
| IMU                | Motion and fall detection | I2C, assuming compatible module |
| Power supply       | Power UNO Q               | USB-C                           |
| Jumper wires       | Sensor connections        | GPIO / I2C                      |

## **Processor allocation**

| Task                      | Linux MPU | STM32 MCU |
| ------------------------- | --------- | --------- |
| Web server                | ✓         |           |
| Camera inference          | ✓         |           |
| Speech-to-text            | ✓         |           |
| Text-to-speech            | ✓         |           |
| Contextual reasoning      | ✓         |           |
| Personalized speech model | ✓         |           |
| ToF sampling              |           | ✓         |
| IMU sampling              |           | ✓         |
| Fall detection            |           | ✓         |
| Sensor filtering          |           | ✓         |
| Safety event generation   |           | ✓         |

# **6. Functional requirements**

## **FR-01 — Wireless camera**

The smartphone shall capture camera frames through the custom web application and transmit them to UNO Q.

| Parameter        | Initial configuration |
| ---------------- | --------------------- |
| Resolution       | 640 × 480             |
| Capture rate     | 5–10 FPS              |
| Encoding         | JPEG                  |
| JPEG quality     | 60–70%                |
| Transport        | Binary WebSocket      |
| Camera selection | Front / rear          |
| Frame buffer     | Latest frame only     |

Requirements:

- Live camera preview.
- Start and stop streaming.
- Automatic reconnection.
- Camera switching.
- Connection status.
- Drop outdated frames when inference is busy.

## **FR-02 — Object detection**

The system shall identify everyday objects using an offline Edge Impulse-compatible object detection model.

**Preferred model:** Pretrained YOLOX-Nano available through Arduino's object detection example, subject to confirming the required Edge Impulse integration.

Alternative models include MobileNet SSD and FOMO.

The system shall extract:

- Object class.
- Confidence score.
- Bounding box or centroid, depending on model.
- Detection timestamp.
- Relative image position.
- Detection persistence.

Example output:

```
{
  "type": "vision",
  "objects": [
    {
      "label": "bottle",
      "confidence": 0.92,
      "position": "center"
    },
    {
      "label": "person",
      "confidence": 0.87,
      "position": "left"
    }
  ]
}
```

The system should announce stable detections rather than every inference result.

**Example:** "There is a bottle in front of you and a person to your left."

## **FR-03 — Distance measurement**

The ToF sensor shall measure the distance to obstacles within its sensing field.

Interactive proximity logic prototype

# **85 cm**

Normal

**Generated response**\
No proximity warning.

| Distance         | State              |
| ---------------- | ------------------ |
| 100 cm and above | Normal             |
| 60–99 cm         | Nearby object      |
| 30–59 cm         | Warning            |
| Below 30 cm      | Critical proximity |

These are provisional demonstration thresholds, not validated safe navigation distances.

Apply median filtering, invalid-reading rejection and hysteresis to reduce false alerts.

## **FR-04 — Fall detection**

The IMU shall monitor acceleration and angular movement to detect possible falls.

Initial implementation:

| Parameter                     | Starting value                |
| ----------------------------- | ----------------------------- |
| IMU sampling                  | 50–100 Hz                     |
| Acceleration impact threshold | Approximately 2.5 g           |
| Orientation change            | Approximately 45–60°          |
| Inactivity confirmation       | 2–3 seconds                   |
| Algorithm                     | Threshold-based state machine |

Acceleration magnitude:

\\[ A=\sqrt{a_x^2+a_y^2+a_z^2} \\]

The thresholds must be calibrated for sensor placement and actual readings.

When a possible fall is detected, the assistant interrupts normal speech and asks:

"Possible fall detected. Are you okay?"

The user can confirm verbally or through the web interface.

The IMU must be body-mounted for meaningful detection. No intentional human falls should be performed during testing.

## **FR-05 — Speech-to-text**

The smartphone shall capture speech and transmit audio to UNO Q for offline transcription.

**Primary model:** Vosk Small English.

| Parameter   | Specification          |
| ----------- | ---------------------- |
| Input       | Microphone             |
| Sample rate | 16 kHz                 |
| Channels    | Mono                   |
| Format      | Signed PCM 16-bit      |
| Transport   | Binary WebSocket       |
| Mode        | Push-to-talk initially |
| Processing  | UNO Q                  |
| Output      | Transcribed text       |

Supported example commands:

| User says                | Action                              |
| ------------------------ | ----------------------------------- |
| What is in front of me?  | Describe detected objects           |
| How far is the obstacle? | Read ToF distance                   |
| What is on my left?      | Filter detections by image position |
| Repeat that              | Repeat previous response            |
| Stop speaking            | Cancel speech                       |
| I am okay                | Acknowledge fall alert              |
| Help me                  | Enter assistance mode               |

Continuous listening is optional after push-to-talk works reliably.

## **FR-06 — Text-to-speech**

The system shall generate speech locally and transmit generated audio to the smartphone.

**Primary engine:** eSpeak NG.\
**Optional upgrade:** Piper.

```
espeak-ng -w response.wav \
  "There is a bottle in front of you."
```

The smartphone plays the resulting WAV audio.

Requirements include speech interruption, duplicate filtering, priority handling, adjustable speech rate and pausing microphone transmission during playback to avoid feedback.

## **FR-07 — Personalized speech assistance**

This is the primary HealthTech AI innovation.

Conventional speech recognition may struggle to interpret impaired articulation or non-standard vocalizations. VOX shall support a personalized Edge Impulse model trained on repeatable sounds representing specific user intentions.

Initial vocabulary:

| Class   | Intended meaning    |
| ------- | ------------------- |
| WATER   | Request water       |
| FOOD    | Request food        |
| HELP    | Request assistance  |
| YES     | Confirmation        |
| NO      | Rejection           |
| STOP    | Stop current action |
| UNKNOWN | Unrecognized sound  |
| NOISE   | Background noise    |

### **Edge Impulse training pipeline**

Collect personalized audio samples

Segment and label recordings

Extract MFCC / MFE features

Train lightweight CNN classifier

Evaluate held-out samples

Export Edge Impulse model

Run local inference on UNO Q

Combine predictions with visual context

For the four-hour MVP, prioritize three to five reliably distinguishable intentions instead of trying to train all classes.

This is personalized limited-vocabulary AAC, not unrestricted speech reconstruction.

## **FR-08 — Contextual intelligence**

The context engine shall combine:

| Input              | Information                       |
| ------------------ | --------------------------------- |
| Vision             | Detected objects and positions    |
| ToF                | Nearest measured distance         |
| IMU                | Motion and safety state           |
| STT                | Spoken question or command        |
| Personalized model | Predicted communication intention |
| Memory             | Recent observations and responses |

The engine shall generate relevant responses rather than independently announcing every sensor reading.

Example multimodal decision

**Vision**

Bottle detected

**Audio**

Ambiguous vocalization

**Context engine**

Water-related intention becomes a stronger candidate.

**Assistant:** "Do you mean you would like some water?"

**User:** Yes.

**Assistant:** "I would like some water, please."

Visual context may influence candidate ranking, but shall not override explicit user input or confirmation.

### **Local LLM — optional**

If sufficient time and computing resources remain:

- Qwen2.5-0.5B Instruct, quantized Q4.
- llama.cpp inference runtime.
- Small context window.
- Structured sensor information as input.

The LLM shall never control critical safety decisions. Those remain deterministic.

# **7. Operational modes**

**Environmental awareness**

Automatically announce important objects and nearby obstacles.

**Interactive assistant**

Answer spoken questions about the environment and recent observations.

**Communication assistance**

Translate personalized vocalizations into understandable, confirmed phrases.

**Safety monitoring**

Continuously monitor proximity and possible falls in the background.

# **8. Custom web application**

## **Technology stack**

| Layer                   | Technology                    |
| ----------------------- | ----------------------------- |
| Frontend                | Vanilla HTML, CSS, JavaScript |
| Camera                  | MediaDevices + Canvas API     |
| Audio capture           | MediaDevices + AudioWorklet   |
| Audio playback          | Web Audio API / HTML Audio    |
| Backend                 | FastAPI                       |
| Server                  | Uvicorn                       |
| Communication           | Binary WebSockets             |
| Discovery               | Avahi mDNS                    |
| Security                | Local HTTPS / WSS             |
| Storage                 | SQLite / JSON                 |
| AI processing           | Python                        |
| MCU firmware            | Arduino C++                   |
| Processor communication | Arduino Bridge                |

No external CDN, Google Fonts, cloud authentication or internet-hosted JavaScript dependencies.

## **Web interface concept**

# **VOX**

Connected

EDGE AI ASSISTIVE COMPANION · UI PROTOTYPE

AwarenessAssistantSpeech

Obstacle distance

# **85 cm**

Normal

Motion status

## **Stable**

Monitoring active

ASSISTANT RESPONSEI can see a bottle and a chair.

Offline mode · UNO Q · Edge Impulse

This is an interactive UI mockup, not a connection to the physical hardware.

## **Accessibility requirements**

The production interface should support large touch targets, high contrast, screen-reader labels, spoken status messages and minimal navigation. Critical controls must remain accessible without relying on color alone.

# **9. Network architecture**

The smartphone and UNO Q connect through the same local Wi-Fi network or phone hotspot.

**Primary address:**

```
https://vox.local:8443
```

**Fallback address:**

```
https://<UNO_Q_IP>:8443
```

mDNS is used only for discovery. It does not transport camera or audio data.

## **API specification**

| Endpoint        | Protocol   | Function                         |
| --------------- | ---------- | -------------------------------- |
| `/`             | HTTPS      | Serve web interface              |
| `/health`       | HTTPS      | Connection and service status    |
| `/api/state`    | HTTPS      | Current system state             |
| `/api/settings` | HTTPS      | Update configuration             |
| `/api/query`    | HTTPS POST | Submit text command              |
| `/api/confirm`  | HTTPS POST | Confirm predicted intention      |
| `/ws/video`     | WSS        | Receive JPEG frames              |
| `/ws/audio`     | WSS        | Receive PCM audio                |
| `/ws/events`    | WSS        | Bidirectional control and events |
| `/audio/{id}`   | HTTPS      | Retrieve generated speech        |

### **Network performance estimates**

| Stream                        | Estimated bandwidth |
| ----------------------------- | ------------------- |
| Camera at 5 FPS, 30 KB/frame  | 1.2 Mbps            |
| Camera at 10 FPS, 30 KB/frame | 2.4 Mbps            |
| Raw microphone audio          | 0.256 Mbps          |
| Sensor events                 | Negligible          |
| TTS audio                     | Intermittent        |

The local network should ordinarily handle these rates. Actual performance depends on signal quality, frame sizes and inference speed.

## **HTTPS requirements**

Camera and microphone capture through mobile browsers requires a secure context.

Use a locally generated CA and server certificate, install the CA on the demonstration phone and include both the mDNS hostname and board IP in the certificate's subject alternative names.

This must be tested before developing the rest of the web application.

# **10. Internal event architecture**

All modules shall communicate through a unified event format.

```
{
  "type": "sensor.distance",
  "source": "mcu",
  "timestamp": 1796790000,
  "priority": 1,
  "data": {
    "distance_mm": 450,
    "valid": true
  }
}
```

## **Event types**

| Event                    | Source             |
| ------------------------ | ------------------ |
| `vision.detections`      | Vision engine      |
| `audio.transcript`       | STT engine         |
| `audio.intent`           | Edge Impulse audio |
| `sensor.distance`        | MCU                |
| `sensor.motion`          | MCU                |
| `safety.fall`            | MCU                |
| `safety.proximity`       | MCU                |
| `assistant.response`     | Context engine     |
| `assistant.confirmation` | User interface     |
| `speech.ready`           | TTS engine         |
| `system.status`          | Backend            |

## **Speech priority queue**

| Priority | Event                    | Behaviour                |
| -------- | ------------------------ | ------------------------ |
| P0       | Possible fall            | Interrupt current speech |
| P1       | Critical proximity       | Immediate warning        |
| P2       | User query               | Respond promptly         |
| P3       | Communication assistance | Confirm and speak        |
| P4       | Object announcement      | Speak when idle          |

Critical safety events must not wait for LLM inference.

# **11. Repository structure**

```
vox/
├── README.md
├── app.yaml
├── requirements.txt
│
├── python/
│   ├── main.py
│   ├── server.py
│   ├── config.py
│   ├── event_bus.py
│   ├── state.py
│   │
│   ├── engines/
│   │   ├── vision.py
│   │   ├── stt.py
│   │   ├── tts.py
│   │   ├── personalized_audio.py
│   │   ├── context.py
│   │   └── speech_queue.py
│   │
│   └── hardware/
│       └── bridge.py
│
├── sketch/
│   ├── sketch.ino
│   ├── tof.h
│   ├── imu.h
│   └── fall_detection.h
│
├── static/
│   ├── index.html
│   ├── style.css
│   ├── app.js
│   ├── camera.js
│   ├── microphone.js
│   ├── audio-worklet.js
│   └── socket.js
│
├── models/
│   ├── vision/
│   ├── vosk/
│   └── personalized/
│
├── certs/
├── data/
├── scripts/
│   ├── setup.sh
│   ├── start.sh
│   └── setup_mdns.sh
│
└── tests/
    ├── test_vision.py
    ├── test_audio.py
    ├── test_sensors.py
    └── test_integration.py
```

The App Lab manifest and directory conventions should be adapted to the actual example project we use.

# **12. Non-functional requirements**

| Requirement             | MVP target                                    |
| ----------------------- | --------------------------------------------- |
| Offline operation       | No internet during inference                  |
| Camera streaming        | 5–10 FPS                                      |
| Object inference        | At least 2 FPS target                         |
| Distance sampling       | 10–20 Hz                                      |
| IMU sampling            | 50–100 Hz                                     |
| Proximity alert latency | Below 500 ms target                           |
| STT response            | Within 3 seconds of completed short utterance |
| TTS generation          | Within 1 second target                        |
| Fall detection          | Within 5 seconds of qualifying event          |
| Memory usage            | Target below 3 GB total                       |
| Reconnection            | Automatic                                     |
| Privacy                 | No external data transmission                 |
| Audio concurrency       | One spoken response at a time                 |

These are engineering targets, not measured benchmarks.

# **13. Four-hour implementation plan**

**Build vertical slices first.** Each team member should produce working components with agreed interfaces instead of building isolated systems that cannot communicate.

## **240-minute development schedule**

Parallel execution assuming four team members.

## **Phase 1 — Foundation (0–30 minutes)**

- Connect UNO Q to local Wi-Fi.
- Start HTTPS web server.
- Configure mDNS and IP fallback.
- Verify phone camera and microphone permissions.
- Run existing object detection example.
- Connect ToF and IMU.
- Download required models and dependencies.

**Deliverable:** All hardware and communication interfaces operational.

## **Phase 2 — Individual pipelines (30–90 minutes)**

- Phone camera → UNO Q → object detection.
- Phone microphone → UNO Q → transcription.
- Text → UNO Q TTS → phone speaker.
- ToF → MCU → distance events.
- IMU → MCU → motion and fall events.
- MCU → Bridge → Python.

**Deliverable:** Every individual pipeline works independently.

## **Phase 3 — Core integration (90–120 minutes)**

- Central event bus.
- Shared system state.
- Object announcements.
- Voice-based questions.
- Distance warnings.
- Possible fall alerts.
- Speech priority queue.

**Deliverable:** Complete basic assistive companion.

## **Phase 4 — AI innovation (120–180 minutes)**

- Personalized vocalization dataset.
- Edge Impulse MFCC/MFE model training.
- Deploy personalized model.
- Contextual intention ranking.
- User confirmation.
- Improve sensor fusion.

**Deliverable:** Personalized communication assistance.

## **Phase 5 — Validation (180–215 minutes)**

- Disconnect internet.
- Test camera and audio simultaneously.
- Test distance warnings.
- Test possible fall events safely.
- Test speech interruptions.
- Test personalized recognition.
- Measure CPU, RAM and inference latency.

## **Phase 6 — Demonstration (215–240 minutes)**

- Freeze code.
- Prepare presentation.
- Prepare demonstration objects.
- Rehearse the complete user interaction.
- Keep a recorded backup demonstration if possible.

# **14. Team allocation**

Assuming a four-member team:

| Member   | Responsibility                             | Deliverable                      |
| -------- | ------------------------------------------ | -------------------------------- |
| Member 1 | Vision + Edge Impulse                      | Object detection pipeline        |
| Member 2 | Web app + networking + audio transport     | Phone input/output interface     |
| Member 3 | Embedded firmware                          | ToF, IMU, fall detection, Bridge |
| Member 4 | STT, TTS, personalized audio + integration | Intelligence engine              |

Member 4 should begin the context engine while the other members build their pipelines. Agree on event formats immediately.

# **15. Master implementation tracker**

Overall progress

# **0%**

0 / 35 tasks

**Infrastructure**

0/5

UNO Q network connection

HTTPS certificate and server

mDNS discovery

Phone camera permissions

Phone microphone permissions

**Vision**

0/5

Pretrained model running

Receive JPEG frames

Local object inference

Stable detection filtering

Publish vision events

**Audio**

0/6

Capture phone microphone

Transmit PCM audio

Vosk offline transcription

eSpeak offline synthesis

Phone audio playback

Audio feedback prevention

**Embedded**

0/5

ToF wiring and sampling

IMU wiring and sampling

Distance filtering

Fall detection state machine

Arduino Bridge integration

**Intelligence**

0/8

Central event bus

Shared context state

Object announcements

Voice query handling

Speech priority queue

Sensor fusion

Personalized Edge Impulse model

Intent confirmation

**Final validation**

0/6

Offline operation test

Combined pipeline test

Safety alert interruption

Resource benchmarking

Demo rehearsal

Presentation

&#x20;Copy current progress

# **16. Risks and fallback strategy**

| Risk                                | Fallback                                                             |
| ----------------------------------- | -------------------------------------------------------------------- |
| HTTPS certificate fails             | Trusted local certificate setup or native streaming app              |
| mDNS fails                          | Direct IP address                                                    |
| WebSocket video is slow             | Reduce FPS and resolution                                            |
| Object inference is slow            | Smaller model / lower inference rate                                 |
| Vosk installation fails             | Whisper.cpp Tiny if already available                                |
| Continuous audio fails              | Push-to-talk recording                                               |
| Piper is too heavy                  | eSpeak NG                                                            |
| Local LLM is too slow               | Deterministic context engine                                         |
| Personalized model accuracy is poor | Reduce vocabulary and require confirmation                           |
| Fall detection false positives      | Combine impact, orientation and inactivity                           |
| Bridge integration fails            | Debug independently; demonstrate partial functionality transparently |
| Phone disconnects                   | MCU continues monitoring; audible phone alerts unavailable           |

# **17. Acceptance criteria**

The MVP is considered successful when:

| Test                             | Expected result                   |
| -------------------------------- | --------------------------------- |
| Show a bottle to camera          | Correct spoken identification     |
| Move obstacle near ToF           | Proximity warning                 |
| Ask about surroundings           | Relevant spoken response          |
| Ask obstacle distance            | Correct measured distance         |
| Produce trained vocalization     | Candidate intention recognized    |
| Confirm predicted intention      | Clear synthesized phrase          |
| Safely simulate fall with sensor | Possible fall alert               |
| Trigger safety event during TTS  | Safety alert interrupts speech    |
| Disconnect internet              | Core system continues functioning |
| Reconnect phone                  | Streaming resumes                 |

# **18. Final demonstration flow**

Scene 1 — Environmental awareness

**Action:** Place a bottle and a chair in the camera's view.

**VOX:** "I can see a bottle and a chair."

Scene 2 — Distance awareness

**Action:** Move an obstacle towards the ToF sensor.

**VOX:** "Caution. An obstacle is approximately 40 centimetres ahead."

Scene 3 — Interactive intelligence

**User:** "What is in front of me?"

**VOX:** "There is a bottle and a chair. The nearest measured obstacle is 40 centimetres away."

Scene 4 — Speech impairment assistance

**Action:** Produce a previously trained vocalization.

**VOX:** "Do you mean you would like some water?"

**User:** "Yes."

**VOX:** "I would like some water, please."

Scene 5 — Safety monitoring

**Action:** Safely simulate a fall using the sensor assembly.

**VOX:** "Possible fall detected. Are you okay?"

Scene 6 — Edge AI validation

Disable internet access while maintaining the local network. Demonstrate that the system continues operating.

# **19. Innovation and judging points**

| Innovation                      | Value                                                              |
| ------------------------------- | ------------------------------------------------------------------ |
| Multimodal intelligence         | Combines visual, acoustic, distance and motion information         |
| Personalized speech AI          | Adapts to individual communication capabilities                    |
| Context-aware AAC               | Uses surroundings to improve intention suggestions                 |
| Dual-processor architecture     | Separates real-time sensing from AI workloads                      |
| Fully offline processing        | Privacy and independence from internet connectivity                |
| Accessible smartphone interface | Reuses existing hardware without requiring specialized peripherals |
| Priority-based assistance       | Safety events take precedence over ordinary interaction            |

# **20. Final priority decision**

**P0 — Must complete**

Wireless camera, object detection, STT, TTS, ToF, IMU, basic context engine and offline operation.

**P1 — Core innovation**

Personalized Edge Impulse speech recognition, contextual intention prediction and user confirmation. Protect development time for this.

**P2 — Only if time remains**

Local LLM, Piper natural voice, persistent memory, continuous listening and polished dashboard.

## **Project resources**

- [Arduino object detection example](https://github.com/arduino/app-bricks-examples/tree/main/inspirational/common/video-generic-object-detection?utm_source=chatgpt.com)
- [Arduino UNO Q custom AI models](https://docs.arduino.cc/tutorials/uno-q/custom-ai-models?utm_source=chatgpt.com)
- [Edge Impulse Studio](https://studio.edgeimpulse.com/?utm_source=chatgpt.com)
- [Vosk offline speech models](https://alphacephei.com/vosk/models?utm_source=chatgpt.com)
- [FastAPI WebSockets](https://fastapi.tiangolo.com/advanced/websockets/?utm_source=chatgpt.com)
- [llama.cpp](https://github.com/ggml-org/llama.cpp?utm_source=chatgpt.com)

**Implementation assumptions and unresolved blockers:** VOX is a provisional name. I've assumed four team members, an Android demonstration phone, English speech recognition and I2C-compatible sensors. Exact ToF and IMU models, ARM64 model compatibility, Edge Impulse deployment, HTTPS certificate trust and real inference performance remain unverified. Initial setup and Edge Impulse training may require internet, even though runtime inference is offline.

The system is an assistive technology prototype, not a medically validated fall detector or a replacement for established mobility aids.

**Start with three parallel tasks immediately: the HTTPS camera web app, the existing object detection example, and the MCU sensor firmware. Do not wait for one component to finish before starting another.**