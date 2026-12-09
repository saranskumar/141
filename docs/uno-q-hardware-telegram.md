# Arduino UNO Q Hardware Migration, Wiring & Telegram Alerts

## 1. Classic Uno to UNO Q Migration Summary

The fall-detection, ToF proximity, and vibration-motor logic runs on the UNO Q's **STM32U585 MCU** (`vision/sketch/sketch.ino`), while the **Qualcomm QRB2210 Linux MPU** runs `vision/python/main.py` and `vision/python/telegram_notifier.py` via `Arduino_RouterBridge`.

| Component | Classic Uno | UNO Q | Notes |
| :--- | :--- | :--- | :--- |
| **IMU SDA** | `A4` | `D20` | Hardware `Wire` (3.3V I2C) |
| **IMU SCL** | `A5` | `D21` | Hardware `Wire` (3.3V I2C) |
| **VL53L0X SDA** | `A4` | `D20` | Shared `Wire` bus (`Wire1` Qwiic is separate) |
| **VL53L0X SCL** | `A5` | `D21` | Shared `Wire` bus |
| **L298N IN1** | `D8` | `D8` | Vibration motor control |
| **L298N IN2** | `D9` | `D9` | Vibration motor control |

### Preserved MCU Algorithm & Thresholds (`vision/sketch/sketch.ino`)
- **IMU Auto-Detection:** `MPU6050`, `BMI160`, `ICM20948`, `LSM6DS` (50 Hz polling)
- **Fall Detection:** `FALL_IMPACT_G = 2.30 g`, `FALL_TILT_DEG = 55.0°`, `CONFIRM_WAIT_MS = 1500 ms`, `ALERT_COOLDOWN_MS = 3000 ms`
- **ToF Proximity & Motor:** `VL53L0X` continuous mode (20 Hz), `OFFSET_MM = 65 mm`, `THRESHOLD_MM = 1000 mm`, motor driven via `D8`/`D9`
- **Calibration:** Serial `'c'` / `'C'` or Telegram `/calibrate` (`recalibrate_imu` Bridge RPC)

---

## 2. Electrical Safety Checklist (UNO Q 3.3V Logic)

1. **Power Supply:** Use a USB-C supply rated for 5V / 3A or better.
2. **3.3V I2C Only:** UNO Q MCU GPIO is **3.3V**. Verify IMU and VL53L0X breakout pull-ups idle at ~3.3V (never 5V) before connecting `D20`/`D21`.
3. **Motor Isolation:** Power the vibration motor from an external motor supply through L298N (`OUT1`/`OUT2`), keep `ENA` jumper installed, and never connect L298N 5V output to UNO Q 3.3V or GPIO.
4. **Common Ground:** Tie UNO Q `GND`, IMU `GND`, VL53L0X `GND`, and L298N `GND` together, keeping motor return current separate from sensor ground wiring.
5. **Step-by-Step Testing:** Keep classic Uno setup as backup until tested in order: (1) UNO Q boot → (2) IMU → (3) VL53L0X → (4) L298N → (5) Combined system.

---

## 3. Arduino Bridge & Telegram Integration

### MCU ↔ Linux Bridge Contract
| Direction | Method | Payload / Return | Purpose |
| :--- | :--- | :--- | :--- |
| MCU → Linux | `linux_started()` | Returns `bool` | MCU waits until Linux App Lab is ready |
| MCU → Linux | `report_141_tof(mm, valid)` | `int`, `bool` | Feeds `SensorContext` distance + speech alerts |
| MCU → Linux | `report_141_motion(moving, fall)` | `bool`, `bool` | Feeds `SensorContext` motion/fall + UI/speech |
| MCU → Linux | `on_fall_alert(impact_g, tilt_deg, dist_mm)` | `float`, `float`, `int` | Triggers Telegram fall alert + local `SensorContext` fall |
| Linux → MCU | `get_status()` | `"imu\|tof\|dist\|motor\|g\|tilt\|state"` | Used by Telegram `/status` |
| Linux → MCU | `recalibrate_imu()` | Status `String` | Used by Telegram `/calibrate` |

### Telegram Bot Commands (`vision/python/telegram_notifier.py`)
Configure `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` via environment variables or `vision/runtime/telegram.json` (`{"bot_token": "...", "chat_id": "..."}`):
- `/ping` — Health check
- `/status` — Queries MCU `get_status` over Bridge
- `/calibrate` — Triggers MCU `recalibrate_imu` over Bridge
- `/test` — Simulates a fall alert (`3.15 g`, `78.0°`, `420 mm`)
