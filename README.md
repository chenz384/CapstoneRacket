# ESP32-C3 IMU 网球拍轨迹追踪系统

## 系统架构

```
┌─────────────┐    WiFi     ┌─────────────────┐    WebSocket    ┌─────────────┐
│  ESP32-C3   │ ──────────> │ Python Server   │ ──────────────> │  Web Browser│
│  + MPU6050  │             │ (传感器融合)    │                 │ (3D显示)    │
└─────────────┘             └─────────────────┘                 └─────────────┘
   IO4 (SCL)                                                            ws://localhost:8765
   IO5 (SDA)
```

## 文件说明

| 文件 | 说明 |
|------|------|
| `esp32_imu_transmitter/esp32_imu_transmitter.ino` | ESP32 C3 Arduino代码 |
| `esp32_racket_server.py` | Python服务器(传感器融合) |
| `index_esp32.html` | 前端显示页面 |
| `app_esp32.js` | 前端JavaScript |
| `index_v5.html` / `app_v5.js` / `racket.py` | 原模拟模式(保留) |

## 硬件连接

```
ESP32-C3 引脚:
├── IO4  -->  MPU6050 SCL
├── IO5  -->  MPU6050 SDA
├── 3.3V -->  MPU6050 VCC
└── GND  -->  MPU6050 GND
```

支持的IMU模块: MPU6050, MPU6500, ICM20600, ICM20602

## 使用步骤

### 1. 配置ESP32代码

编辑 `esp32_imu_transmitter/esp32_imu_transmitter.ino`，修改WiFi配置:

```cpp
const char* ssid = "你的WiFi名称";
const char* password = "你的WiFi密码";
```

### 2. 烧录ESP32

1. 打开 Arduino IDE
2. 选择开发板: `ESP32C3 Dev Module`
3. 选择正确端口
4. 上传代码

烧录后，ESP32会通过串口输出IP地址，格式类似:
```
WebSocket URL: ws://192.168.1.100:8765
```

### 3. 修改Python服务器IP

编辑 `esp32_racket_server.py`，修改ESP32的IP地址:

```python
ESP32_IP = "192.168.1.100"  # 修改为ESP32的实际IP地址
```

### 4. 运行服务器

```bash
python esp32_racket_server.py
```

### 5. 打开网页

在浏览器中打开 `index_esp32.html`

## 传感器融合说明

Python服务器使用 **Madgwick AHRS** 算法将6轴IMU数据融合为四元数:

- **加速度计(ACC)**: 提供绝对方向参考，但有噪声和振动问题
- **陀螺仪(GYRO)**: 提供角速度，短期内准确但会漂移

Madgwick滤波器通过梯度下降法融合两者，输出稳定的四元数用于3D旋转表示。

### 滤波器参数调整

在 `esp32_racket_server.py` 中:

```python
BETA = 0.1  # 滤波器增益
```

- **值越大**: 响应越快，对加速度计信任度高，但会有抖动
- **值越小**: 越平滑，对陀螺仪信任度高，但响应延迟大

## 原始文件(模拟模式)

如需使用原来的模拟轨迹模式:

1. 运行: `python racket.py`
2. 打开: `index_v5.html`

## 依赖安装

```bash
pip install numpy websockets
```

## 故障排除

### ESP32无法连接WiFi
- 确认WiFi名称和密码正确
- 检查2.4GHz频段(ESP32不支持5GHz)

### MPU6050未找到
- 检查I2C接线是否正确
- 确认MPU6050地址(默认0x68)

### 网页无法连接服务器
- 确认Python服务器已运行
- 检查IP地址是否正确
- 确认防火墙允许8765端口
