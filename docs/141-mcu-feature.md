# 141 MCU feature specification

## Purpose and status

141 uses an Arduino UNO Q to give the user a local vibration cue when the distance sensor sees a nearby obstacle. The same board monitors motion and reports a possible fall to the App Lab application. The STM32U585 MCU makes both decisions from sensor readings. The Linux application receives readings and events over Arduino Bridge and handles any configured external alerts.

**Status** · The firmware and Bridge integration are implemented. An earlier board check confirmed the status RPC. The latest recorded diagnostics showed distance unavailable, and bench tests for the assembled sensors, motor, and fall detection are pending.

## Wiring and assembly

| UNO Q or supply connection | Destination | Function |
| --- | --- | --- |
| `D20 / SDA` (`PB11`) | IMU `SDA` and VL53L0X `SDA` | Shared I²C data |
| `D21 / SCL` (`PB10`) | IMU `SCL` and VL53L0X `SCL` | Shared I²C clock |
| `+3V3 OUT` | Power input of both 3.3 V-compatible sensor breakouts | Sensor power |
| `D8` (`PB4`) | L298N `IN1` | Motor drive |
| `D9` (`PB8`) | L298N `IN2` | Motor drive |
| UNO Q `GND` | Both sensor grounds and L298N `GND` | Common reference |
| External motor supply positive and negative | L298N `VS` and `GND`, respectively | Motor power |
| L298N `OUT1` and `OUT2` | One vibration motor lead per terminal | Motor output |

Power the UNO Q over USB-C and wire with both supplies disconnected. Use the digital-header `D20/D21` pair with 3.3 V I²C pull-ups. Fit the L298N `ENA` jumper. Set the separate `5V-EN` regulator jumper according to the module and motor supply. The exact sensor power terminals and motor supply voltage depend on the installed parts. [Pin locations, regulator wiring, and voltage limits](uno-q-hardware-telegram.md#1-mcu-wiring-and-pinout)

The VL53L0X default address is `0x29`. Use a 3.3 V-compatible IMU breakout at `0x68` or `0x69`, which are the two addresses the sketch probes. LSM6DS breakouts at `0x6A` or `0x6B` require a firmware change. [MCU firmware](../vision/sketch/sketch.ino)

## Firmware behavior

| Feature | Trigger or condition | Expected behavior |
| --- | --- | --- |
| Obstacle vibration | Valid corrected distance below 1,000 mm | Drive `D8` high and `D9` low. Compute corrected distance by subtracting 65 mm from the raw reading and clamping at zero. The loop schedules ToF reads every 50 ms. |
| Motor off | Startup after GPIO initialization, a corrected distance of 1,000 mm or more, an invalid reading, or a read timeout | Drive both motor inputs low. |
| Upright calibration | Startup, serial `c`, or Bridge recalibration | Hold the assembly upright and still while the MCU collects 20 acceleration samples within 0.25 g of 1 g. The monitor prints `[CAL] Upright baseline locked`. |
| Possible fall | Acceleration magnitude reaches at least 2.30 g after calibration, and tilt is at least 55° after the 1.5 s confirmation interval | Log the possible fall, keep the indicator on, and notify Linux once for that event when the Bridge is ready. The loop schedules IMU reads every 20 ms. |
| Re-arm | The branch firmware waits at least 3 s after confirmation and clears once acceleration is below 2.30 g. The local firmware revision also requires at least 1 s at tilt of 25° or less and acceleration within 0.16 g of 1 g. | Clear the fall state and turn off the indicator. |

## App Lab integration

- `linux_started()` signals that the Linux app has registered its Bridge callbacks.
- `report_141_tof(mm, valid)` sends distance and validity. The app clears distance on an invalid report and filters valid readings. App alert thresholds are defined in the Linux sensor logic.
- `report_141_motion(moving, possible_fall)` updates the motion and fall state. `on_fall_alert(impact_g, tilt_deg, dist_mm)` sends the confirmed event and uses `-1` for unavailable distance.
- `get_status()` exposes sensor, motor, acceleration, tilt, and state for diagnostics. `recalibrate_imu()` starts a fresh upright baseline.

External delivery depends on the deployed app, contact configuration, and network services. Verify it independently of the MCU bench checks. [App Bridge registration](../vision/python/main.py) · [Linux sensor handling](../vision/python/safety.py) · [Telegram integration](uno-q-hardware-telegram.md#3-arduino-bridge--telegram-integration)

## Bench acceptance checks

| Check | Pass criteria |
| --- | --- |
| Sensor bring-up | With motor power disconnected, the serial monitor shows both sensor initialization messages. A stationary upright assembly locks the IMU baseline. |
| Distance and vibration | After powering the motor driver, place a flat target at about 50 cm. The serial monitor reports a valid distance and `Motor: ON`, and the motor vibrates. Move the target until the corrected reading is at least 1,000 mm. The monitor reports `Motor: OFF` and the motor stops. |
| Missing or invalid ToF | Power down, disconnect the ToF breakout, and reboot. The sketch reports the sensor missing and leaves the motor off. If a read timeout can be reproduced separately, verify that motor output turns off and the app clears the distance. |
| Possible fall and recovery | Use a padded bench fixture or controlled sensor rig. Keep the setup upright after a qualifying bump to verify rejection, then perform a separate impact-and-tilt simulation to verify a single alert and re-arm after upright recovery. Disable external dispatch during this check. |
| Bridge and local operation | Verify Linux receives status, distance, and motion while connected. With the Linux app stopped, verify the local motor cue still follows valid distance readings. |

Record the actual breakout models, motor rating, supply voltage, firmware build, and result for each check before marking the hardware integration complete.
