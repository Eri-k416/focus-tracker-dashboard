#include <Arduino.h>
#include <ArduinoJson.h>
#include <PubSubClient.h>
#include <WiFi.h>

// ============================================================================
// 1. KONFIGURASI WIFI & MQTT
// ============================================================================
const char* ssid = "Irfansyah~4G";
const char* password = "19972007";
const char* mqtt_server = "broker.hivemq.com";
const int mqtt_port = 1883;
const char* mqtt_topic_pub = "sic8/katasakirayoaja/studycase/studytracker/pub";
const char* mqtt_topic_cmd = "sic8/katasakirayoaja/studycase/studytracker/cmd";

WiFiClient espClient;
PubSubClient client(espClient);

// ============================================================================
// 2. PEMETAAN PIN FISIK ESP32 DEVKIT V1 (WIRING FIX)
// ============================================================================
const int buzled = 19;    // Buzzer (+) -> D19
const int echoULS = 17;   // HC-SR04 ECHO -> RX2 (via resistor 10k)
const int trigULS = 16;   // HC-SR04 TRIG -> TX2
const int analogPRS = 34; // LDR AO -> D34

const int RED_PIN = 25;   // LED RGB R -> D25
const int GREEN_PIN = 26; // LED RGB G -> D26
const int BLUE_PIN = 27;  // LED RGB B -> D27

const bool IS_COMMON_ANODE = false; // Common Cathode -> GND via 220 Ohm

// PWM properties (ESP32 Arduino Core 2.x LEDC channels)
const int PWM_FREQ = 5000;
const int PWM_RES = 8;
const int RED_CH = 2;
const int GREEN_CH = 3;
const int BLUE_CH = 4;

// ============================================================================
// 3. STATE & TIMING NON-BLOCKING (MILLIS)
// ============================================================================
unsigned long lastLoopTime = 0;
unsigned long lastBuzzerTime = 0;
unsigned long lastReconnectAttempt = 0;
bool statusBuzzer = false;

// State aktuator murni dikendalikan oleh hasil clustering backend Python
int activeCluster = -1;
bool buzzerCmd = false;
String buzzerModeCmd = "off";
bool oneShotPending = false;
bool oneShotRunning = false;
uint8_t redCmd = 0;
uint8_t greenCmd = 0;
uint8_t blueCmd = 0;
int brightnessCmd = 0;

uint8_t applyPolarity(uint8_t val) {
  return IS_COMMON_ANODE ? (uint8_t)(255 - val) : val;
}

void setColor(uint8_t red, uint8_t green, uint8_t blue) {
  ledcWrite(RED_CH, applyPolarity(red));
  ledcWrite(GREEN_CH, applyPolarity(green));
  ledcWrite(BLUE_CH, applyPolarity(blue));
}

void applyRgbCommand() {
  setColor(redCmd, greenCmd, blueCmd);
}

void stopBuzzer() {
  noTone(buzled);
  digitalWrite(buzled, LOW);
  statusBuzzer = false;
}

void updateBuzzer() {
  unsigned long now = millis();

  if (buzzerModeCmd == "alarm" || (buzzerModeCmd == "off" && buzzerCmd)) {
    if (now - lastBuzzerTime >= 300) {
      lastBuzzerTime = now;
      statusBuzzer = !statusBuzzer;
      if (statusBuzzer) {
        tone(buzled, 2000);
      } else {
        noTone(buzled);
      }
    }
  } else if (buzzerModeCmd == "beep_once") {
    if (oneShotPending) {
      oneShotPending = false;
      oneShotRunning = true;
      lastBuzzerTime = now;
      statusBuzzer = true;
      tone(buzled, 2000);
    } else if (oneShotRunning && (now - lastBuzzerTime >= 120)) {
      oneShotRunning = false;
      stopBuzzer();
    }
  } else {
    oneShotPending = false;
    oneShotRunning = false;
    if (statusBuzzer) {
      stopBuzzer();
    }
  }
}

void setup_wifi() {
  delay(10);
  Serial.println();
  Serial.print("Menghubungkan ke WiFi: ");
  Serial.println(ssid);

  WiFi.mode(WIFI_STA);
  WiFi.begin(ssid, password);

  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }

  Serial.println();
  Serial.println("WiFi Terhubung!");
  Serial.print("IP Address: ");
  Serial.println(WiFi.localIP());
}

// Callback asinkron saat hasil prediksi K-Means masuk dari backend Python via MQTT
void mqttCallback(char* topic, byte* payload, unsigned int length) {
  if (length == 0 || strcmp(topic, mqtt_topic_cmd) != 0) return;

  JsonDocument doc;
  DeserializationError error = deserializeJson(doc, payload, length);
  if (error) {
    Serial.print("Gagal parse JSON: ");
    Serial.println(error.c_str());
    return;
  }

  int newCluster = doc["cluster"] | -1;
  bool clusterChanged = (newCluster != activeCluster);
  activeCluster = newCluster;

  buzzerCmd = doc["buzzer"] | false;
  String newMode = doc["buzzer_mode"] | (buzzerCmd ? "alarm" : "off");
  bool modeChanged = (newMode != buzzerModeCmd);
  buzzerModeCmd = newMode;

  brightnessCmd = constrain((int)(doc["brightness"] | 0), 0, 255);
  redCmd = constrain((int)(doc["r"] | brightnessCmd), 0, 255);
  greenCmd = constrain((int)(doc["g"] | brightnessCmd), 0, 255);
  blueCmd = constrain((int)(doc["b"] | brightnessCmd), 0, 255);

  if (buzzerModeCmd == "beep_once" && (clusterChanged || modeChanged)) {
    oneShotPending = true;
    oneShotRunning = false;
  } else if (buzzerModeCmd == "off" && !buzzerCmd) {
    oneShotPending = false;
    oneShotRunning = false;
    stopBuzzer();
  }

  applyRgbCommand();

  const char* statusStr = doc["status"] | "Unknown";
  Serial.printf("[CMD] %s | RGB=(%u,%u,%u) | brightness=%d | buzzer_mode=%s\n",
                statusStr, redCmd, greenCmd, blueCmd, brightnessCmd, buzzerModeCmd.c_str());
}

void reconnectNonBlocking() {
  if (client.connected()) return;

  unsigned long now = millis();
  if (now - lastReconnectAttempt < 3000) return;
  lastReconnectAttempt = now;

  Serial.print("Menghubungkan ke MQTT Broker...");
  String clientId = "ESP32Client-" + String((uint32_t)ESP.getEfuseMac(), HEX);

  if (client.connect(clientId.c_str())) {
    Serial.println("Terhubung!");
    client.subscribe(mqtt_topic_cmd);
    Serial.print("Subscribed ke: ");
    Serial.println(mqtt_topic_cmd);
  } else {
    Serial.print("Gagal, rc=");
    Serial.print(client.state());
    Serial.println(" coba lagi dalam 3 detik");
  }
}

float bacaJarakCm() {
  digitalWrite(trigULS, LOW);
  delayMicroseconds(2);
  digitalWrite(trigULS, HIGH);
  delayMicroseconds(10);
  digitalWrite(trigULS, LOW);

  unsigned long duration = pulseIn(echoULS, HIGH, 30000);
  if (duration == 0) {
    return 400.0f;
  }
  return (duration * 0.034f) / 2.0f;
}

int deteksiCahaya() {
  // SKALA TERBALIK SESUAI KALIBRASI (JANGAN DIUBAH):
  // Nilai mendekati 100 = GELAP, nilai kecil = TERANG
  int rawValue = analogRead(analogPRS);
  return constrain(map(rawValue, 0, 4095, 100, 0), 0, 100);
}

void setup() {
  Serial.begin(115200);
  pinMode(buzled, OUTPUT);
  pinMode(echoULS, INPUT);
  pinMode(trigULS, OUTPUT);
  pinMode(analogPRS, INPUT);

  analogReadResolution(12);

  ledcSetup(RED_CH, PWM_FREQ, PWM_RES);
  ledcSetup(GREEN_CH, PWM_FREQ, PWM_RES);
  ledcSetup(BLUE_CH, PWM_FREQ, PWM_RES);
  ledcAttachPin(RED_PIN, RED_CH);
  ledcAttachPin(GREEN_PIN, GREEN_CH);
  ledcAttachPin(BLUE_PIN, BLUE_CH);
  setColor(0, 0, 0);
  stopBuzzer();

  setup_wifi();
  client.setServer(mqtt_server, mqtt_port);
  client.setBufferSize(512);
  client.setCallback(mqttCallback);
}

void loop() {
  if (!client.connected()) {
    stopBuzzer();
    setColor(0, 0, 0);
    reconnectNonBlocking();
  } else {
    client.loop();
  }

  updateBuzzer();

  if (client.connected() && millis() - lastLoopTime >= 500) {
    lastLoopTime = millis();

    int nilaiCahaya = deteksiCahaya();
    float jarak = bacaJarakCm();

    char jsonBuffer[128];
    snprintf(jsonBuffer, sizeof(jsonBuffer),
             "{\"jarak\":%.1f,\"cahaya\":%d}",
             jarak,
             nilaiCahaya);

    client.publish(mqtt_topic_pub, jsonBuffer);
    Serial.print("Kirim MQTT JSON: ");
    Serial.println(jsonBuffer);
  }
}
