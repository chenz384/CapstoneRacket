#include <Wire.h>
#include <WiFi.h>
#include <WiFiUdp.h>

const char* ssid = "Birdring";
const char* password = "20020717";

// 你的 ESP32-C3 I2C 引脚
const int SDA_PIN = 20;
const int SCL_PIN = 21;

// MPU6050 / MPU9255 I2C 地址
const uint8_t MPU = 0x68;

// 电脑 IP 和端口
WiFiUDP udp;
IPAddress pcIP(192, 168, 0, 175);
const int port = 4210;

// 六轴原始数据
int16_t ax, ay, az, gx, gy, gz;

void setup() {
  Serial.begin(115200);
  delay(1000);

  Serial.println();
  Serial.println("ESP32 IMU UDP Transmitter Starting...");

  // 初始化 I2C
  Wire.begin(SDA_PIN, SCL_PIN);
  Serial.println("I2C started");

  // 检查 MPU 是否在线
  Wire.beginTransmission(MPU);
  byte err = Wire.endTransmission();

  if (err == 0) {
    Serial.println("MPU found at 0x68");
  } else {
    Serial.print("MPU not found! I2C error = ");
    Serial.println(err);
  }

  // 唤醒 MPU
  Wire.beginTransmission(MPU);
  Wire.write(0x6B);   // PWR_MGMT_1
  Wire.write(0x00);   // 唤醒
  Wire.endTransmission();

  delay(100);

  // 连接 WiFi
  WiFi.begin(ssid, password);
  Serial.print("Connecting to WiFi");

  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }

  Serial.println();
  Serial.println("WiFi connected");
  Serial.print("ESP32 IP: ");
  Serial.println(WiFi.localIP());

  // 启动 UDP
  udp.begin(port);
  Serial.print("UDP started on port ");
  Serial.println(port);
}

bool readMPU() {
  Wire.beginTransmission(MPU);
  Wire.write(0x3B);                 // 从 ACCEL_XOUT_H 开始读
  if (Wire.endTransmission(false) != 0) {
    Serial.println("I2C write failed");
    return false;
  }

  int n = Wire.requestFrom(MPU, 14, true);
  if (n != 14) {
    Serial.print("MPU read failed, bytes = ");
    Serial.println(n);
    return false;
  }

  ax = (Wire.read() << 8) | Wire.read();
  ay = (Wire.read() << 8) | Wire.read();
  az = (Wire.read() << 8) | Wire.read();

  Wire.read();  // 温度高字节，跳过
  Wire.read();  // 温度低字节，跳过

  gx = (Wire.read() << 8) | Wire.read();
  gy = (Wire.read() << 8) | Wire.read();
  gz = (Wire.read() << 8) | Wire.read();

  return true;
}

void loop() {
  if (readMPU()) {
    char msg[100];

    snprintf(msg, sizeof(msg), "%d,%d,%d,%d,%d,%d",
             ax, ay, az, gx, gy, gz);

    // 串口输出
    Serial.println(msg);

    // UDP 发送
    udp.beginPacket(pcIP, port);
    udp.print(msg);
    udp.endPacket();
  } else {
    Serial.println("Failed to read MPU");
  }

  delay(10);   // 大约 100 Hz
}