#include <Arduino_RouterBridge.h>
#include <Wire.h>
#include <VL53L0X.h>
#include <math.h>

// =====================================================
// HARDWARE CONFIGURATION (Arduino UNO Q)
// =====================================================
// IMU + VL53L0X share hardware I2C on UNO Q (3.3V logic ONLY):
//   SDA = D20
//   SCL = D21
// L298N motor driver:
//   IN1 = D8
//   IN2 = D9

VL53L0X sensor;

// L298N motor driver
const uint8_t IN1_PIN = 8;
const uint8_t IN2_PIN = 9;

// TOF settings
const int16_t OFFSET_MM = 65;
const uint16_t THRESHOLD_MM = 1000;

// =====================================================
// FALL DETECTION THRESHOLDS
// =====================================================
const float FALL_IMPACT_G = 2.30f;
const float FALL_TILT_DEG = 55.0f;

const uint32_t CONFIRM_WAIT_MS = 1500;
const uint32_t ALERT_COOLDOWN_MS = 3000;

// =====================================================
// IMU CHIP TYPES
// =====================================================
enum ImuChipType {
  CHIP_NONE = 0,
  CHIP_MPU6050,
  CHIP_BMI160,
  CHIP_ICM20948,
  CHIP_LSM6DS
};

enum DetectorState {
  STATE_IDLE = 0,
  STATE_CONFIRMING,
  STATE_COOLDOWN
};

ImuChipType chipType = CHIP_NONE;
DetectorState state = STATE_IDLE;

uint8_t imuAddr = 0x68;
float accelLsbPerG = 4096.0f;

// =====================================================
// TIMERS
// =====================================================
uint32_t stateStartMs = 0;
uint32_t lastPollMs = 0;
uint32_t lastTofMs = 0;
uint32_t lastPrintMs = 0;
uint32_t lastRetryMs = 0;
uint32_t lastBridgeTofMs = 0;
uint32_t lastBridgeMotionMs = 0;
uint32_t lastLinuxCheckMs = 0;

// =====================================================
// BRIDGE & SENSOR STATE
// =====================================================
bool linuxReady = false;
bool fallActive = false;

// =====================================================
// IMU VARIABLES
// =====================================================
bool hasBaseline = false;
uint8_t calSamples = 0;

float sumAx = 0;
float sumAy = 0;
float sumAz = 0;

float baseAx = 0;
float baseAy = 0;
float baseAz = 1;

float curAx = 0;
float curAy = 0;
float curAz = 0;

float curMag = 0;
float curTilt = 0;
float peakImpactG = 0;

// =====================================================
// TOF VARIABLES
// =====================================================
bool tofReady = false;
bool tofValid = false;
bool trigger_motor = false;

uint16_t raw_mm = 0;
int16_t corrected_mm = 0;

// =====================================================
// I2C HELPERS
// =====================================================
bool i2cPing(uint8_t addr) {
  Wire.beginTransmission(addr);
  return Wire.endTransmission() == 0;
}

bool writeReg(uint8_t reg, uint8_t val) {
  Wire.beginTransmission(imuAddr);
  Wire.write(reg);
  Wire.write(val);
  return Wire.endTransmission() == 0;
}

bool readRegs(uint8_t startReg, uint8_t *buf, uint8_t len) {
  Wire.beginTransmission(imuAddr);
  Wire.write(startReg);
  if (Wire.endTransmission(false) != 0)
    return false;
  if (Wire.requestFrom(imuAddr, len) != len)
    return false;
  for (uint8_t i = 0; i < len; i++) {
    buf[i] = Wire.read();
  }
  return true;
}

uint8_t readReg1(uint8_t reg) {
  uint8_t v = 0;
  return readRegs(reg, &v, 1) ? v : 0xFF;
}

// =====================================================
// IMU DETECTION AND INITIALIZATION
// =====================================================
bool detectAndInitIMU() {
  if (i2cPing(0x68))
    imuAddr = 0x68;
  else if (i2cPing(0x69))
    imuAddr = 0x69;
  else {
    Serial.println(F("[IMU ERROR] Device not found"));
    chipType = CHIP_NONE;
    return false;
  }

  uint8_t id00 = readReg1(0x00);
  uint8_t id0F = readReg1(0x0F);

  if (id00 == 0xEA) {
    chipType = CHIP_ICM20948;
    writeReg(0x7F, 0x00);
    writeReg(0x06, 0x80);
    delay(100);
    writeReg(0x06, 0x01);
    writeReg(0x07, 0x00);
    writeReg(0x7F, 0x20);
    writeReg(0x14, 0x04);
    writeReg(0x7F, 0x00);
    accelLsbPerG = 4096.0f;
  } else if (id00 == 0xD1) {
    chipType = CHIP_BMI160;
    writeReg(0x7E, 0xB6);
    delay(100);
    writeReg(0x7E, 0x11);
    delay(25);
    writeReg(0x41, 0x08);
    accelLsbPerG = 4096.0f;
  } else if (id0F == 0x69 || id0F == 0x6A || id0F == 0x6C) {
    chipType = CHIP_LSM6DS;
    writeReg(0x10, 0x4C);
    accelLsbPerG = 4098.36f;
  } else {
    chipType = CHIP_MPU6050;
    writeReg(0x6B, 0x80);
    delay(100);
    writeReg(0x6B, 0x00);
    delay(50);
    writeReg(0x6C, 0x00);
    writeReg(0x1A, 0x03);
    writeReg(0x19, 0x09);
    writeReg(0x1C, 0x10);
    accelLsbPerG = 4096.0f;
  }

  Serial.println(F("[IMU] Initialized successfully"));
  return true;
}

// =====================================================
// READ ACCELEROMETER
// =====================================================
bool readAccelG(float &ax, float &ay, float &az) {
  uint8_t raw[6];
  int16_t rx = 0, ry = 0, rz = 0;

  switch (chipType) {
    case CHIP_MPU6050:
      if (!readRegs(0x3B, raw, 6)) return false;
      rx = (int16_t)((raw[0] << 8) | raw[1]);
      ry = (int16_t)((raw[2] << 8) | raw[3]);
      rz = (int16_t)((raw[4] << 8) | raw[5]);
      break;
    case CHIP_ICM20948:
      if (!readRegs(0x2D, raw, 6)) return false;
      rx = (int16_t)((raw[0] << 8) | raw[1]);
      ry = (int16_t)((raw[2] << 8) | raw[3]);
      rz = (int16_t)((raw[4] << 8) | raw[5]);
      break;
    case CHIP_BMI160:
      if (!readRegs(0x12, raw, 6)) return false;
      rx = (int16_t)((raw[1] << 8) | raw[0]);
      ry = (int16_t)((raw[3] << 8) | raw[2]);
      rz = (int16_t)((raw[5] << 8) | raw[4]);
      break;
    case CHIP_LSM6DS:
      if (!readRegs(0x28, raw, 6)) return false;
      rx = (int16_t)((raw[1] << 8) | raw[0]);
      ry = (int16_t)((raw[3] << 8) | raw[2]);
      rz = (int16_t)((raw[5] << 8) | raw[4]);
      break;
    default:
      return false;
  }

  ax = rx / accelLsbPerG;
  ay = ry / accelLsbPerG;
  az = rz / accelLsbPerG;
  return true;
}

// =====================================================
// CALIBRATION
// =====================================================
void resetCalibration() {
  hasBaseline = false;
  calSamples = 0;
  sumAx = sumAy = sumAz = 0;
  state = STATE_IDLE;
  fallActive = false;
  peakImpactG = 0;
  digitalWrite(LED_BUILTIN, LOW);
  Serial.println(F("[CAL] Hold upright and still"));
}

void updateBaseline(float ax, float ay, float az, float mag) {
  if (hasBaseline || fabsf(mag - 1.0f) > 0.25f)
    return;

  sumAx += ax;
  sumAy += ay;
  sumAz += az;
  calSamples++;

  if (calSamples >= 20) {
    baseAx = sumAx / calSamples;
    baseAy = sumAy / calSamples;
    baseAz = sumAz / calSamples;
    hasBaseline = true;
    Serial.println(F("[CAL] Upright baseline locked"));
  }
}

// =====================================================
// TILT CALCULATION
// =====================================================
float computeTiltDeg(float ax, float ay, float az) {
  if (!hasBaseline)
    return 0;

  float m1 = sqrtf(ax * ax + ay * ay + az * az);
  float m2 = sqrtf(baseAx * baseAx + baseAy * baseAy + baseAz * baseAz);
  if (m1 < 0.1f || m2 < 0.1f)
    return 0;

  float cosT = constrain((ax * baseAx + ay * baseAy + az * baseAz) / (m1 * m2), -1.0f, 1.0f);
  return acosf(cosT) * 57.29578f;
}

const char* stateStr(DetectorState s) {
  if (s == STATE_IDLE) return "IDLE";
  if (s == STATE_CONFIRMING) return "CONFIRMING";
  return "COOLDOWN";
}

// =====================================================
// BRIDGE RPC HANDLERS (CALLED FROM LINUX / TELEGRAM)
// =====================================================
String getStatus() {
  int imuOk = (chipType != CHIP_NONE) ? 1 : 0;
  int tofOk = (tofReady && tofValid) ? 1 : 0;
  int distOut = (tofReady && tofValid) ? (int)corrected_mm : -1;
  int motorOut = trigger_motor ? 1 : 0;
  return String(imuOk) + "|" + String(tofOk) + "|" + String(distOut) + "|" +
         String(motorOut) + "|" + String(curMag, 2) + "|" +
         String(curTilt, 1) + "|" + String(stateStr(state));
}

String recalibrateImu() {
  if (chipType == CHIP_NONE) {
    return "IMU not detected; cannot recalibrate.";
  }
  resetCalibration();
  return "IMU baseline recalibration started. Hold device upright and still.";
}

// =====================================================
// TOF INITIALIZATION
// =====================================================
void initTOF() {
  sensor.setTimeout(500);
  if (!sensor.init()) {
    Serial.println(F("[TOF ERROR] VL53L0X not detected"));
    tofReady = false;
    return;
  }
  sensor.setMeasurementTimingBudget(33000);
  sensor.startContinuous();
  tofReady = true;
  Serial.println(F("[TOF] VL53L0X initialized successfully"));
}

// =====================================================
// SETUP
// =====================================================
void setup() {
  Serial.begin(115200);
  Bridge.begin();
  Bridge.provide("get_status", getStatus);
  Bridge.provide("recalibrate_imu", recalibrateImu);

  // Both sensors use hardware I2C on UNO Q (SDA=D20, SCL=D21)
  Wire.begin();
#if defined(WIRE_HAS_TIMEOUT)
  Wire.setWireTimeout(3000, true);
#endif

  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);

  pinMode(IN1_PIN, OUTPUT);
  pinMode(IN2_PIN, OUTPUT);
  digitalWrite(IN1_PIN, LOW);
  digitalWrite(IN2_PIN, LOW);

  Serial.println(F("=============================="));
  Serial.println(F(" IMU + TOF FALL DETECTION"));
  Serial.println(F("=============================="));

  detectAndInitIMU();
  initTOF();

  Serial.println(F("[SYSTEM] Ready"));
  Serial.println(F("[CAL] Hold upright and still"));
  Serial.println(F("[CAL] Send 'c' to recalibrate"));
}

// =====================================================
// MAIN LOOP
// =====================================================
void loop() {
  uint32_t now = millis();

  // Check if Linux App Lab Python side is ready
  if (!linuxReady && now - lastLinuxCheckMs >= 2000) {
    lastLinuxCheckMs = now;
    bool started = false;
    if (Bridge.call("linux_started").result(started) && started) {
      linuxReady = true;
      Serial.println(F("[BRIDGE] Linux companion connected"));
    }
  }

  // Serial calibration command
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == 'c' || c == 'C') {
      resetCalibration();
    }
  }

  // Retry IMU if not detected
  if (chipType == CHIP_NONE && now - lastRetryMs >= 2000) {
    lastRetryMs = now;
    detectAndInitIMU();
  }

  // IMU fall detection (50 Hz)
  if (chipType != CHIP_NONE && now - lastPollMs >= 20) {
    lastPollMs = now;
    if (readAccelG(curAx, curAy, curAz)) {
      curMag = sqrtf(curAx * curAx + curAy * curAy + curAz * curAz);
      curTilt = computeTiltDeg(curAx, curAy, curAz);

      if (state == STATE_IDLE) {
        updateBaseline(curAx, curAy, curAz, curMag);
        if (hasBaseline && curMag >= FALL_IMPACT_G) {
          peakImpactG = curMag;
          state = STATE_CONFIRMING;
          stateStartMs = now;
          digitalWrite(LED_BUILTIN, HIGH);
          Serial.println(F("[EVENT] Impact detected. Checking fall..."));
        }
      } else if (state == STATE_CONFIRMING) {
        if (curMag > peakImpactG)
          peakImpactG = curMag;

        if (now - stateStartMs >= CONFIRM_WAIT_MS) {
          if (curTilt >= FALL_TILT_DEG) {
            fallActive = true;
            Serial.println(F("=============================="));
            Serial.println(F("*** FALL ALERT! ***"));
            Serial.print(F("Peak impact: "));
            Serial.print(peakImpactG, 2);
            Serial.println(F(" g"));
            Serial.print(F("Tilt: "));
            Serial.print(curTilt, 1);
            Serial.println(F(" degrees"));
            Serial.println(F("=============================="));

            if (linuxReady) {
              int distArg = (tofReady && tofValid) ? (int)corrected_mm : -1;
              Bridge.notify("report_141_motion", false, true);
              Bridge.notify("on_fall_alert", peakImpactG, curTilt, distArg);
            }

            state = STATE_COOLDOWN;
            stateStartMs = now;
          } else {
            digitalWrite(LED_BUILTIN, LOW);
            Serial.print(F("[IGNORED] Bending/bump. Tilt: "));
            Serial.println(curTilt, 1);
            state = STATE_IDLE;
          }
        }
      } else if (state == STATE_COOLDOWN &&
                 now - stateStartMs >= ALERT_COOLDOWN_MS &&
                 curMag < FALL_IMPACT_G) {
        digitalWrite(LED_BUILTIN, LOW);
        fallActive = false;
        state = STATE_IDLE;
        Serial.println(F("[STATE] Re-armed"));
      }

      if (linuxReady && now - lastBridgeMotionMs >= 300) {
        lastBridgeMotionMs = now;
        bool moving = fabsf(curMag - 1.0f) > 0.16f;
        Bridge.notify("report_141_motion", moving, fallActive);
      }
    }
  }

  // TOF distance detection (20 Hz)
  if (tofReady && now - lastTofMs >= 50) {
    lastTofMs = now;
    raw_mm = sensor.readRangeContinuousMillimeters();

    if (sensor.timeoutOccurred()) {
      tofValid = false;
      digitalWrite(IN1_PIN, LOW);
      digitalWrite(IN2_PIN, LOW);
      trigger_motor = false;
      Serial.println(F("[TOF ERROR] Read timeout"));
    } else {
      corrected_mm = (int16_t)raw_mm - OFFSET_MM;
      if (corrected_mm < 0)
        corrected_mm = 0;

      tofValid = (raw_mm < 8000);
      trigger_motor = (tofValid && corrected_mm < THRESHOLD_MM);

      if (trigger_motor) {
        digitalWrite(IN1_PIN, HIGH);
        digitalWrite(IN2_PIN, LOW);
      } else {
        digitalWrite(IN1_PIN, LOW);
        digitalWrite(IN2_PIN, LOW);
      }
    }

    if (linuxReady && now - lastBridgeTofMs >= 150) {
      lastBridgeTofMs = now;
      int reportedMm = (tofValid && corrected_mm > 0) ? (int)corrected_mm : (tofValid ? 1 : 0);
      Bridge.notify("report_141_tof", reportedMm, tofValid);
    }
  }

  // Serial monitor output
  if (now - lastPrintMs >= 250) {
    lastPrintMs = now;
    Serial.print(F("IMU | G: "));
    Serial.print(curMag, 2);
    Serial.print(F(" | Tilt: "));
    Serial.print(curTilt, 1);
    Serial.print(F(" | State: "));
    Serial.print(stateStr(state));
    Serial.print(F(" || TOF | Distance: "));
    if (tofReady && tofValid) {
      Serial.print(corrected_mm);
      Serial.print(F(" mm | Motor: "));
      Serial.print(trigger_motor ? F("ON") : F("OFF"));
    } else if (tofReady) {
      Serial.print(F("OUT OF RANGE | Motor: OFF"));
    } else {
      Serial.print(F("NOT READY"));
    }
    Serial.println();
  }
}
