#include <WiFi.h>
#include <HTTPClient.h>
#include <BLEDevice.h>
#include <BLEUtils.h>
#include <BLEScan.h>

// ─── WIFI CONFIG ───────────────────────
const char* ssid = "YOUR_WIFI_NAME";
const char* password = "YOUR_WIFI_PASSWORD";

// ─── SERVER API ───────────────────────
const char* serverURL = "http://192.168.1.5:5000/api/device"; 
// ⚠️ Replace with your PC IP (not 127.0.0.1)
// Set this to the same value as the server's GUARDIAN_API_TOKEN.
const char* guardianApiToken = "REPLACE_WITH_GUARDIAN_API_TOKEN";

// ─── BLE SCAN SETTINGS ────────────────
BLEScan* pBLEScan;
int scanTime = 5; // seconds

void setup() {
  Serial.begin(115200);

  // WiFi connect
  WiFi.begin(ssid, password);
  Serial.print("Connecting WiFi");

  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }

  Serial.println("\nConnected!");

  // BLE init
  BLEDevice::init("");
  pBLEScan = BLEDevice::getScan();
  pBLEScan->setActiveScan(true);
}

void loop() {

  Serial.println("Scanning BLE devices...");
  BLEScanResults results = pBLEScan->start(scanTime, false);

  for (int i = 0; i < results.getCount(); i++) {
    BLEAdvertisedDevice device = results.getDevice(i);

    String mac = device.getAddress().toString().c_str();
    int rssi = device.getRSSI();

    Serial.println(mac + " | RSSI: " + String(rssi));

    sendToServer(mac, rssi);
  }

  pBLEScan->clearResults();
  delay(3000);
}

// ─── SEND DATA ─────────────────────────
void sendToServer(String mac, int rssi) {

  if (WiFi.status() == WL_CONNECTED) {

    HTTPClient http;
    http.begin(serverURL);
    http.addHeader("Content-Type", "application/json");
    http.addHeader("Authorization", String("Bearer ") + guardianApiToken);

    String json = "{";
    json += "\"device_id\":\"" + mac + "\",";
    json += "\"signal_strength\":" + String(rssi);
    json += "}";

    int code = http.POST(json);

    Serial.println("Sent: " + json);
    Serial.println("Response: " + String(code));

    http.end();
  }
}