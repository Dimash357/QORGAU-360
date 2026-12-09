// QORGAU 360 — example ESP32 sensor node (Arduino core for ESP32).
//
// Sends vibration, temperature, smoke and an SOS button to
// POST /api/iot/v1/telemetry every 10 s, and immediately when the button is pressed.
// This is an example for a pilot, not a certified fire or earthquake alarm:
// vibration only warns staff, it never declares an emergency by itself.
//
// Wiring used in this example (change to your hardware):
//   MPU-6050 accelerometer  I2C SDA 21, SCL 22       -> vibration, g
//   DS18B20 temperature     data pin 4 (4.7k pull-up) -> temperature, °C
//   MQ-2 smoke sensor       analog pin 34             -> smoke, rough % (needs calibration)
//   SOS button              pin 27 to GND             -> button 1
//
// Libraries: Adafruit MPU6050, OneWire, DallasTemperature (all from the Library Manager).
// Copy secrets.example.h to secrets.h and fill it in; secrets.h must not be committed.

#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <Wire.h>
#include <Adafruit_MPU6050.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include "secrets.h"  // WIFI_SSID, WIFI_PASSWORD, QORGAU_URL, DEVICE_KEY, optional ROOT_CA

const uint8_t PIN_TEMP = 4;
const uint8_t PIN_SMOKE = 34;
const uint8_t PIN_SOS = 27;
const unsigned long SEND_EVERY_MS = 10000;

Adafruit_MPU6050 mpu;
OneWire oneWire(PIN_TEMP);
DallasTemperature thermometer(&oneWire);
bool haveMpu = false;
unsigned long lastSend = 0;
volatile bool sosPressed = false;

void IRAM_ATTR onSos() { sosPressed = true; }

void connectWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) delay(250);
}

// Peak acceleration change over ~200 ms, minus gravity, in g.
float readVibration() {
  if (!haveMpu) return 0;
  float peak = 0;
  for (int i = 0; i < 40; i++) {
    sensors_event_t a, g, t;
    mpu.getEvent(&a, &g, &t);
    float total = sqrt(a.acceleration.x * a.acceleration.x + a.acceleration.y * a.acceleration.y +
                       a.acceleration.z * a.acceleration.z) / 9.80665;
    peak = max(peak, fabsf(total - 1.0f));
    delay(5);
  }
  return peak;
}

float readTemperature() {
  thermometer.requestTemperatures();
  float c = thermometer.getTempCByIndex(0);
  return c == DEVICE_DISCONNECTED_C ? NAN : c;
}

// MQ-2 gives a raw voltage, not a calibrated obscuration. Map it roughly and calibrate on site.
float readSmoke() {
  return analogRead(PIN_SMOKE) * 100.0 / 4095.0 / 10.0;
}

int post(const String& body) {
  connectWifi();
  if (WiFi.status() != WL_CONNECTED) return -1;
  HTTPClient http;
  WiFiClientSecure tls;
  String url = String(QORGAU_URL) + "/api/iot/v1/telemetry";
  if (url.startsWith("https://")) {
#ifdef ROOT_CA
    tls.setCACert(ROOT_CA);
#else
    tls.setInsecure();  // testing only: set ROOT_CA for a real installation
#endif
    http.begin(tls, url);
  } else {
    http.begin(url);  // plain HTTP: only on a closed test network
  }
  http.addHeader("Content-Type", "application/json");
  http.addHeader("Authorization", String("Device ") + DEVICE_KEY);
  http.setTimeout(8000);
  int code = http.POST(body);
  http.end();
  return code;
}

void sendTelemetry(bool sos) {
  String body = "{\"readings\":[";
  body += "{\"metric\":\"vibration\",\"value\":" + String(readVibration(), 3) + "}";
  float t = readTemperature();
  if (!isnan(t)) body += ",{\"metric\":\"temperature\",\"value\":" + String(t, 1) + "}";
  body += ",{\"metric\":\"smoke\",\"value\":" + String(readSmoke(), 2) + "}";
  if (sos) body += ",{\"metric\":\"button\",\"value\":1}";
  body += "]}";
  int code = post(body);
  Serial.printf("telemetry -> %d\n", code);
  if (sos && code != 202) sosPressed = true;  // keep trying until the server has the SOS
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_SOS, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(PIN_SOS), onSos, FALLING);
  Wire.begin(21, 22);
  haveMpu = mpu.begin();
  if (haveMpu) mpu.setAccelerometerRange(MPU6050_RANGE_2_G);
  thermometer.begin();
  connectWifi();
}

void loop() {
  if (sosPressed) {
    sosPressed = false;
    sendTelemetry(true);
    lastSend = millis();
  }
  if (millis() - lastSend >= SEND_EVERY_MS) {
    sendTelemetry(false);
    lastSend = millis();
  }
  delay(20);
}
