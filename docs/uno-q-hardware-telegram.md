# Arduino UNO Q Hardware Migration, Wiring & Telegram Alerts

## 1. MCU wiring and pinout

The 141 [MCU sketch](../vision/sketch/sketch.ino) runs the IMU, VL53L0X distance sensor, and vibration motor on the UNO Q's **STM32U585**. The Qualcomm QRB2210 Linux MPU runs the Python app and Telegram notifier. Arduino Bridge links the processors on the board.

| UNO Q header marking | STM32 pin | Connect to |
| :--- | :--- | :--- |
| **D20 / SDA** on JDIGITAL | PB11 | SDA on both the IMU and VL53L0X |
| **D21 / SCL** on JDIGITAL | PB10 | SCL on both the IMU and VL53L0X |
| **D8** on JDIGITAL | PB4 | L298N `IN1` |
| **D9 / ~D9** on JDIGITAL | PB8 | L298N `IN2` |
| **+3V3 OUT** on JANALOG | — | Power input of each sensor breakout if it supports 3.3 V supply |
| **GND** | — | IMU GND, VL53L0X GND, L298N GND, and external motor supply negative |

With the component side facing you and USB-C at the top, `D21/SCL` and `D20/SDA` are the top two sockets on the right. The sketch uses `Wire` on those pins. The analog-header `A4/D18`, `A5/D19` pair and the Qwiic connector each use a separate bus. [Arduino UNO Q full pinout](https://docs.arduino.cc/resources/pinouts/ABX00162-full-pinout.pdf) · [Arduino UNO Q user manual](https://docs.arduino.cc/tutorials/uno-q/user-manual)

### Sensors

- **IMU:** Use one breakout that supports 3.3 V I²C, such as a suitable MPU6050, BMI160, or level-shifted ICM-20948 module. Follow the breakout's I²C mode and address-strap settings. The sketch probes the 7-bit addresses `0x68` and `0x69`. Common LSM6DS variants, including LSM6DSOX, use `0x6A` or `0x6B` and require a firmware update to the address probe. The sketch polls for acceleration, so leave interrupt pins unwired. [SparkFun ICM-20948 hookup guide](https://learn.sparkfun.com/tutorials/sparkfun-9dof-imu-icm-20948-breakout-hookup-guide) · [ST LSM6DSOX datasheet](https://www.st.com/resource/en/datasheet/lsm6dsox.pdf#page=18)
- **VL53L0X:** The default 7-bit address is `0x29`. On a Pololu #2490 carrier, feed 3.3 V into `VIN` and leave `VDD` open. On other carriers, check which pin accepts 3.3 V and where SDA/SCL are pulled up. With one sensor, leave `XSHUT` open if the carrier already pulls it high, and leave `GPIO1` / `INT` open. [Pololu VL53L0X carrier pinout](https://www.pololu.com/product/2490)
- **I²C pull-ups:** Both SDA and SCL should idle near 3.3 V. If the bus has no pull-ups, a 4.7 kΩ resistor from each line to 3.3 V is a starting point for short bench wiring. Keep 5 V off the shared bus. [Arduino I²C wiring example](https://docs.arduino.cc/tutorials/nano-33-ble/i2c/)

### Vibration motor and power

| L298N module connection | Wiring |
| :--- | :--- |
| `IN1` / `IN2` | UNO Q `D8` / `D9`. The L298 recognizes 3.3 V control signals with its logic supply in range. |
| `ENA` | Keep the channel A enable jumper fitted on modules that provide it. |
| `OUT1` / `OUT2` | One vibration-motor lead to each terminal. |
| `VS` / `VMS` (often labeled `+12V`) | External motor supply positive. Select the supply for the motor rating and the driver's voltage drop. The label alone does not specify the voltage to use. |
| `GND` | External motor supply negative and UNO Q ground. Run the motor supply return directly to the driver. |
| `5V` and `5V-EN` | Check the module's regulator voltage range. With the regulator enabled and its supply in range, the `5V` terminal is an output. With the regulator jumper removed on modules that support external logic power, feed regulated 5 V into the terminal. Keep this terminal separate from the UNO Q power and GPIO pins. |

The `ENA` jumper enables channel A. The `5V-EN` jumper controls the module's regulator. Allow for the L298's voltage drop when checking whether a low-voltage motor will start. [ST L298 datasheet](https://www.st.com/resource/en/datasheet/l298.pdf#page=5) · [SunFounder L298N module documentation](https://docs.sunfounder.com/projects/sf-components/en/latest/component_l298n_module.html)

## 2. Voltage limits and bench check

- Power the UNO Q through USB-C with a 5 V / 3 A supply and cable. Use `+3V3 OUT` for compatible sensor breakouts and leave `IOREF` as a voltage reference. [Arduino UNO Q datasheet](https://docs.arduino.cc/resources/datasheets/ABX00162-datasheet.pdf#page=12)
- Keep `D3/PB0`, `A0/PA4`, and `A1/PA5` away from 5 V. ST classifies all three MCU pads as TT (3.6 V-tolerant), including `D3/PB0` even though the general warning on Arduino's pinout only names `A0` and `A1`. Use 3.3 V logic on Qwiic (`PD13` SDA, `PD12` SCL) and 1.8 V logic on MPU signal pins. Arduino labels the Qwiic *connector* `A4` in the board datasheet. The analog-header pin `A4/D18` is a separate signal. [ST STM32U585 datasheet, Tables 26–27](https://www.st.com/resource/en/datasheet/stm32u585ai.pdf#page=107) · [Arduino UNO Q datasheet, section 9.3](https://docs.arduino.cc/resources/datasheets/ABX00162-datasheet.pdf#page=29)

1. Wire the sensors with power off and leave the motor supply disconnected. On first power-up, open the sketch monitor at `115200` and look for both initialization messages. If needed, check that SDA/SCL idle near 3.3 V and verify the 7-bit sensor addresses with an I²C scan on `Wire`.
2. Hold the assembly upright and still until `[CAL] Upright baseline locked` appears. Send `c` in the monitor or use Telegram `/calibrate` to repeat calibration.
3. Power down, connect the driver and motor, then reboot. Move a target from beyond 1 m to inside 1 m. For a valid corrected reading below 1,000 mm, the monitor should report `Motor: ON` and the motor should vibrate. The firmware subtracts 65 mm from the raw reading. Verify that the motor stops when the corrected distance rises to 1,000 mm or more.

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
