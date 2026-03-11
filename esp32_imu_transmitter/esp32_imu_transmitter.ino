#include <Wire.h>
#include <WiFi.h>
#include <WiFiUdp.h>

const char* ssid = "Birdr1ng";
const char* password = "20020717";

// 你的 ESP32-C3 I2C 引脚
const int SDA_PIN = 20;
const int SCL_PIN = 21;

// MPU6050 / MPU9255 I2C 地址
const uint8_t MPU = 0x68;

// 电脑 IP 和端口
WiFiUDP udp;
IPAddress pcIP(192, 168, 0, 175);
const int pcPort = 4210;
const int listenPort = 4211;

// 状态机
enum State { STANDBY, CALIBRATING, RECORDING };
State currentState = STANDBY;

// 六轴原始数据
int16_t ax, ay, az, gx, gy, gz;

// UDP 缓冲区
char incomingPacket[128];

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

  // 初始状态：让 MPU 进入睡眠（省电）
  mpuSleep();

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

  // 启动 UDP（用于接收命令）
  udp.begin(listenPort);
  Serial.print("UDP listening on port ");
  Serial.println(listenPort);

  // 发送就绪消息给电脑
  udp.beginPacket(pcIP, pcPort);
  udp.print("READY");
  udp.endPacket();

  Serial.println("Waiting for commands...");
}

// 让 MPU 进入睡眠模式
void mpuSleep() {
  Wire.beginTransmission(MPU);
  Wire.write(0x6B);   // PWR_MGMT_1
  Wire.write(0x40);   // 置位 SLEEP 位
  Wire.endTransmission();
  Serial.println("MPU in sleep mode");
}

// 唤醒 MPU
void mpuWake() {
  Wire.beginTransmission(MPU);
  Wire.write(0x6B);   // PWR_MGMT_1
  Wire.write(0x00);   // 唤醒
  Wire.endTransmission();
  delay(100);  // 等待 MPU 稳定
  Serial.println("MPU woken up");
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
  // 检查是否有 UDP 命令
  int packetSize = udp.parsePacket();
  if (packetSize) {
    int len = udp.read(incomingPacket, sizeof(incomingPacket) - 1);
    if (len > 0) {
      incomingPacket[len] = '\0';
    }

    Serial.print("Received command: ");
    Serial.println(incomingPacket);

    if (strcmp(incomingPacket, "START_CALIBRATE") == 0) {
      mpuWake();
      currentState = CALIBRATING;
      Serial.println("Mode: CALIBRATING");
    }
    else if (strcmp(incomingPacket, "START_RECORD") == 0) {
      mpuWake();
      currentState = RECORDING;
      Serial.println("Mode: RECORDING");
    }
    else if (strcmp(incomingPacket, "STOP") == 0) {
      currentState = STANDBY;
      mpuSleep();
      Serial.println("Mode: STANDBY");
    }
  }

  // 根据状态决定是否读取 IMU
  if (currentState != STANDBY) {
    if (readMPU()) {
      char msg[100];

      // 添加状态前缀，方便电脑区分
      if (currentState == CALIBRATING) {
        snprintf(msg, sizeof(msg), "CAL,%d,%d,%d,%d,%d,%d",
                 ax, ay, az, gx, gy, gz);
      } else {  // RECORDING
        snprintf(msg, sizeof(msg), "REC,%d,%d,%d,%d,%d,%d",
                 ax, ay, az, gx, gy, gz);
      }

      // 串口输出
      Serial.println(msg);

      // UDP 发送
      udp.beginPacket(pcIP, pcPort);
      udp.print(msg);
      udp.endPacket();
    }

    delay(10);   // 大约 100 Hz
  } else {
    // 待机状态：稍微等待一下再检查命令
    delay(100);
  }
}
