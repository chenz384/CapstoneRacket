# esp32_racket_server.py
# 从UDP读取ESP32的6轴IMU数据，进行传感器融合后转发给前端
#
# IMU 轴向约定（与 3D 场景一致）：
#   Y+ = 球拍向上（拍头方向）
#   X+ = 拍面右侧（logo 往侧面）
#   Z+ = 垂直于拍面朝外（logo 往外）
# 校准姿势：直立校准（拍头朝上），静止时 ay≈+16384，ax≈0, az≈0

import asyncio
import json
import math
import time
import threading
import numpy as np
import websockets

import os
from flask import Flask, send_file, send_from_directory, jsonify, request

# ESP32 配置 - 用于发送控制命令
ESP32_IP = "192.168.0.222"  # ESP32 的 IP 地址
ESP32_CMD_PORT = 4211       # ESP32 监听命令的端口

# Flask app for serving web page and calibration API（工作目录 = 本脚本所在目录）
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__)


@app.after_request
def add_cors(resp):
    """允许跨域：从 file:// 或其它端口打开页面时也能调用 API"""
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp

# UDP配置 - 接收ESP32数据
UDP_HOST = "0.0.0.0"  # 监听所有网络接口
UDP_PORT = 4210

# 发送到前端的WebSocket端口
HOST = "localhost"
WS_PORT = 8765

# 传感器融合参数
SAMPLE_HZ = 50
DT = 1.0 / SAMPLE_HZ

# Madgwick滤波器参数 (调整beta平衡稳定性与响应速度)
# beta 高：更依赖加速度计，收敛快但可能有抖动
# beta 低：更依赖陀螺仪，稳定但收敛慢
BETA = 0.02  # 很低，主要靠陀螺仪积分，很稳定（允许缓慢漂移）

# 坐标系转换：你的设备 Y 轴大致向上，Madgwick 期望 Z 轴向上
def convert_to_madgwick_frame(ax, ay, az, gx, gy, gz):
    """将传感器坐标转换为 Madgwick 期望的坐标 (Z-up)"""
    gx_m = gx
    gy_m = gz
    gz_m = -gy
    ax_m = ax
    ay_m = az
    az_m = -ay
    return ax_m, ay_m, az_m, gx_m, gy_m, gz_m


def accel_to_quaternion(ax, ay, az):
    """只用加速度计计算倾斜四元数（像水平仪，无积分无漂移）"""
    global last_accel, accel_buffer

    # 滑动平均滤波（进一步减少噪声）
    accel_buffer.append((ax, ay, az))
    if len(accel_buffer) > ACCEL_SMOOTH:
        accel_buffer.pop(0)
    ax = sum(a[0] for a in accel_buffer) / len(accel_buffer)
    ay = sum(a[1] for a in accel_buffer) / len(accel_buffer)
    az = sum(a[2] for a in accel_buffer) / len(accel_buffer)

    # 低通滤波平滑
    if last_accel is None:
        last_accel = (ax, ay, az)
    else:
        ax = last_accel[0] * (1 - ACCEL_ALPHA) + ax * ACCEL_ALPHA
        ay = last_accel[1] * (1 - ACCEL_ALPHA) + ay * ACCEL_ALPHA
        az = last_accel[2] * (1 - ACCEL_ALPHA) + az * ACCEL_ALPHA
        last_accel = (ax, ay, az)

    # 归一化加速度
    norm = math.sqrt(ax*ax + ay*ay + az*az)
    if norm < 0.01:
        return (1, 0, 0, 0)
    ax, ay, az = ax/norm, ay/norm, az/norm

    # 计算 Pitch 和 Roll
    pitch = math.atan2(-ax, ay)
    roll = math.atan2(az, ay)

    # 转换为四元数
    cy = math.cos(pitch * 0.5)
    sy = math.sin(pitch * 0.5)
    cr = math.cos(roll * 0.5)
    sr = math.sin(roll * 0.5)

    w = cr * cy + sr * sy
    x = sr * cy - cr * sy
    y = cr * sy + sr * cy
    z = cr * cy

    return (w, x, y, z)

# ==============================
# 全局数据缓存
# ==============================
latest_quaternion = None
USE_ACCEL_ONLY = True  # True = 只用加速度计（像水平仪，完全不漂移）

# 低通滤波器参数 (0.0-1.0，越高越平滑)
ACCEL_ALPHA = 0.08  # 0.08 = 强烈平滑
ACCEL_SMOOTH = 5   # 滑动平均窗口大小，越大越不敏感
accel_buffer = []
last_accel = None
imu_lock = asyncio.Lock()

# 校准参数
calibration_samples = []
CALIBRATION_COUNT = 100
ax_offset = ay_offset = az_offset = 0
gx_offset = gy_offset = gz_offset = 0
calibrating = False

# 记录参数
recording = False
recorded_data = []  # 存储录制的四元数数据
record_lock = threading.Lock()

# 线程锁，用于Flask和asyncio之间共享校准状态
import threading
calib_lock = threading.Lock()

# 发送命令给 ESP32
def send_command_to_esp32(cmd):
    """通过 UDP 发送控制命令给 ESP32"""
    import socket
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.sendto(cmd.encode(), (ESP32_IP, ESP32_CMD_PORT))
        sock.close()
        print(f"Sent command to ESP32: {cmd}", flush=True)
    except Exception as e:
        print(f"Failed to send command to ESP32: {e}", flush=True)

# ==============================
# Flask routes for web UI and calibration API
# ==============================
@app.route('/')
def index():
    return send_file(os.path.join(BASE_DIR, 'index_v5.html'))


# 静态资源：前端脚本和模型，避免 404
@app.route('/app_v5.js')
def serve_app_js():
    return send_from_directory(BASE_DIR, 'app_v5.js')


@app.route('/models/<path:path>')
def serve_models(path):
    return send_from_directory(os.path.join(BASE_DIR, 'models'), path)


@app.route('/calibrate', methods=['OPTIONS'])
@app.route('/start-recording', methods=['OPTIONS'])
@app.route('/stop-recording', methods=['OPTIONS'])
def options_cors():
    return "", 204

@app.route('/calibrate', methods=['POST'])
def calibrate():
    global calibrating
    print(">>> POST /calibrate received", flush=True)
    # 发送命令唤醒 ESP32 的 IMU
    print(">>> Sending START_CALIBRATE command to ESP32...", flush=True)
    send_command_to_esp32("START_CALIBRATE")
    with calib_lock:
        calibrating = True
    print(">>> Calibrating flag set to True", flush=True)
    return jsonify({"status": "calibrating", "message": "Keep sensor still for 2 seconds"})

@app.route('/calibration-status')
def calibration_status():
    with calib_lock:
        is_calibrating = calibrating
    return jsonify({"calibrating": is_calibrating})

@app.route('/start-recording', methods=['POST'])
def start_recording():
    global recording, recorded_data
    print(">>> POST /start-recording received", flush=True)
    # 发送命令唤醒 ESP32 的 IMU
    send_command_to_esp32("START_RECORD")
    with record_lock:
        recording = True
        recorded_data = []
    return jsonify({"status": "recording", "message": "Recording started"})

@app.route('/stop-recording', methods=['POST'])
def stop_recording():
    global recording
    print(">>> POST /stop-recording received", flush=True)
    # 发送命令让 ESP32 进入休眠
    send_command_to_esp32("STOP")
    with record_lock:
        recording = False
    return jsonify({"status": "stopped", "message": "Recording stopped", "frame_count": len(recorded_data)})

@app.route('/get-recorded-data')
def get_recorded_data():
    with record_lock:
        return jsonify({"data": recorded_data})

# ==============================
# Madgwick AHRS 传感器融合算法
# ==============================
class MadgwickFilter:
    def __init__(self, beta=0.1, sample_period=1/50):
        self.beta = beta
        self.q = np.array([1.0, 0.0, 0.0, 0.0], dtype=float)
        self.sample_period = sample_period
    
    def update(self, gyro, accel, sample_period=None):
        """sample_period: 若传入则用真实时间间隔，否则用初始化时的固定值"""
        dt = sample_period if sample_period is not None else self.sample_period
        q = self.q.copy()
        gx, gy, gz = gyro
        ax, ay, az = accel

        norm = math.sqrt(ax*ax + ay*ay + az*az)
        if norm == 0:
            return self.q
        ax /= norm
        ay /= norm
        az /= norm

        q0, q1, q2, q3 = q[0], q[1], q[2], q[3]

        _2q0 = 2.0 * q0
        _2q1 = 2.0 * q1
        _2q2 = 2.0 * q2
        _2q3 = 2.0 * q3
        _4q0 = 4.0 * q0
        _4q1 = 4.0 * q1
        _4q2 = 4.0 * q2
        _8q1 = 8.0 * q1
        _8q2 = 8.0 * q2
        q0q0 = q0 * q0
        q1q1 = q1 * q1
        q2q2 = q2 * q2
        q3q3 = q3 * q3

        s0 = _4q0 * q2q2 + _2q2 * ax + _4q0 * q1q1 - _2q1 * ay
        s1 = _4q1 * q3q3 - _2q3 * ax + 4.0 * q0q0 * q1 - _2q0 * ay - _4q1 + _8q1 * q1q1 + _8q1 * q2q2 + _4q1 * az
        s2 = 4.0 * q0q0 * q2 + _2q0 * ax + _4q2 * q3q3 - _2q3 * ay - _4q2 + _8q2 * q1q1 + _8q2 * q2q2 + _4q2 * az
        s3 = 4.0 * q1q1 * q3 - _2q1 * ax + 4.0 * q2q2 * q3 - _2q2 * ay

        s_norm = math.sqrt(s0*s0 + s1*s1 + s2*s2 + s3*s3)
        if s_norm > 0:
            s0 /= s_norm
            s1 /= s_norm
            s2 /= s_norm
            s3 /= s_norm

        qDot1 = 0.5 * (-q1 * gx - q2 * gy - q3 * gz)
        qDot2 = 0.5 * (q0 * gx + q2 * gz - q3 * gy)
        qDot3 = 0.5 * (q0 * gy - q1 * gz + q3 * gx)
        qDot4 = 0.5 * (q0 * gz + q1 * gy - q2 * gx)

        q0 += (qDot1 - self.beta * s0) * dt
        q1 += (qDot2 - self.beta * s1) * dt
        q2 += (qDot3 - self.beta * s2) * dt
        q3 += (qDot4 - self.beta * s3) * dt

        self.q = np.array([q0, q1, q2, q3], dtype=float)
        norm = math.sqrt(q0*q0 + q1*q1 + q2*q2 + q3*q3)
        if norm > 0:
            self.q /= norm

        return self.q
    
    def get_quaternion(self):
        return self.q.copy()


# 全局滤波器实例
madgwick = MadgwickFilter(beta=BETA, sample_period=DT)

# ==============================
# 数据转换函数
# ==============================
def imu_to_quaternion(ax, ay, az, gx, gy, gz, dt_sec=None):
    """将6轴IMU数据转换为四元数。dt_sec=真实时间间隔(秒)，必须传入才能避免猛转。"""

    # 先应用校准偏移
    ax = ax - ax_offset
    ay = ay - ay_offset
    az = az - az_offset
    gx = gx - gx_offset
    gy = gy - gy_offset
    gz = gz - gz_offset

                # 转换为 Madgwick 期望的坐标系 (Z-up)
    ax, ay, az, gx, gy, gz = convert_to_madgwick_frame(ax, ay, az, gx, gy, gz)

    # 调试：打印转换后的陀螺仪
    # print(f"[GYRO] g=({gx:.1f}, {gy:.1f}, {gz:.1f}) deg/s")

    # 转换陀螺仪单位: deg/s -> rad/s
    gyro_rad = np.array([gx * math.pi / 180.0, gy * math.pi / 180.0, gz * math.pi / 180.0])

    # 归一化加速度计: 原始值 / 16384 = g值 (MPU6050 2g范围)
    accel = np.array([ax / 16384.0, ay / 16384.0, az / 16384.0])

    # 限制范围防止异常值
    accel = np.clip(accel, -3.0, 3.0)

    # ZUPT 静止检测：更严格的阈值 (< 2 deg/s)
    gyro_mag = np.linalg.norm(gyro_rad)
    GYRO_THRESHOLD = 0.035  # 2 deg/s ≈ 0.035 rad/s

    if USE_ACCEL_ONLY:
        # 纯加速度计模式（像水平仪，无积分无漂移）
        q = accel_to_quaternion(accel[0], accel[1], accel[2])
    else:
        is_stationary = gyro_mag < GYRO_THRESHOLD
        if is_stationary:
            gyro_rad = np.array([0.0, 0.0, 0.0])
        q = madgwick.update(gyro_rad, accel, sample_period=dt_sec)

    return q


# ==============================
# UDP接收任务 - 独立运行
# ==============================
def parse_imu_data(data_str):
    """解析ESP32发来的IMU数据字符串"""
    try:
        # 新格式: "CAL,ax,ay,az,gx,gy,gz" 或 "REC,ax,ay,az,gx,gy,gz"
        # 旧格式: "ax,ay,az,gx,gy,gz" (兼容)
        parts = data_str.split(',')
        
        # 检测数据格式
        if len(parts) == 7:
            # 新格式：带前缀
            prefix = parts[0]
            ax = int(parts[1])
            ay = int(parts[2])
            az = int(parts[3])
            gx = int(parts[4])
            gy = int(parts[5])
            gz = int(parts[6])
            return (ax, ay, az, gx, gy, gz)
        elif len(parts) == 6:
            # 旧格式：直接是6个数
            ax = int(parts[0])
            ay = int(parts[1])
            az = int(parts[2])
            gx = int(parts[3])
            gy = int(parts[4])
            gz = int(parts[5])
            return (ax, ay, az, gx, gy, gz)
    except Exception as e:
        print(f"Parse error: {e}")
    return None


async def udp_receiver():
    """UDP接收任务 - 独立运行，不断接收ESP32数据"""
    print("Starting UDP receiver...")
    
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(('0.0.0.0', UDP_PORT))
    sock.setblocking(False)
    print(f"UDP listening on port {UDP_PORT}")
    print("Waiting for calibration... Click the Calibrate button on the web page.")

    global latest_quaternion, ax_offset, ay_offset, az_offset, gx_offset, gy_offset, gz_offset, calibrating

    # 初始化校准变量 - 使用全局的 calibrating
    cal_count = 0
    calibration_samples_local = []
    last_imu_t = time.perf_counter()

    while True:
        try:
            data, addr = sock.recvfrom(1024)
            data_str = data.decode('utf-8', errors='ignore').strip()

            # 解析IMU数据（不再每条打印，避免校准完成后刷屏）
            imu_data = parse_imu_data(data_str)
            if imu_data:
                ax, ay, az, gx, gy, gz = imu_data

                now_t = time.perf_counter()
                dt_sec = max(0.001, min(0.1, now_t - last_imu_t))
                last_imu_t = now_t

                # 校准阶段：收集静止时的偏移量
                with calib_lock:
                    is_calibrating = calibrating

                if is_calibrating:
                    calibration_samples_local.append((ax, ay, az, gx, gy, gz))
                    cal_count += 1
                    print(f"Calibrating: {cal_count}/{CALIBRATION_COUNT}")
                    
                    if cal_count >= CALIBRATION_COUNT:
                        # 计算加速度计平均值作为偏移
                        ax_mean = sum(s[0] for s in calibration_samples_local) / len(calibration_samples_local)
                        ay_mean = sum(s[1] for s in calibration_samples_local) / len(calibration_samples_local)
                        az_mean = sum(s[2] for s in calibration_samples_local) / len(calibration_samples_local)
                        
                        # 计算陀螺仪平均值作为偏移
                        gx_mean = sum(s[3] for s in calibration_samples_local) / len(calibration_samples_local)
                        gy_mean = sum(s[4] for s in calibration_samples_local) / len(calibration_samples_local)
                        gz_mean = sum(s[5] for s in calibration_samples_local) / len(calibration_samples_local)
                        
                        # 校准逻辑：直立校准，Y+ 向上，静止时 ay≈+16384(1g)，ax≈0, az≈0
                        ax_offset = ax_mean
                        ay_offset = ay_mean - 16384   # Y 向上时 1g 在 +Y
                        az_offset = az_mean
                        
                        # 陀螺仪偏移：静止时应该为0
                        gx_offset = gx_mean
                        gy_offset = gy_mean
                        gz_offset = gz_mean
                        
                        print(f"Calibration done! Accel offsets: ax={ax_offset:.0f}, ay={ay_offset:.0f}, az={az_offset:.0f}")
                        print(f"Calibration done! Gyro offsets: gx={gx_offset:.0f}, gy={gy_offset:.0f}, gz={gz_offset:.0f}")
                        with calib_lock:
                            calibrating = False
                        calibration_samples_local = []  # 清空校准数据
                    
                    continue  # 校准期间不发送数据

                # 转换为四元数（用真实 dt 避免高采样率时猛转）
                q = imu_to_quaternion(ax, ay, az, gx, gy, gz, dt_sec=dt_sec)
                
                if q is not None:
                    async with imu_lock:
                        latest_quaternion = q
                    
                    # 记录模式：保存数据
                    with record_lock:
                        is_recording = recording
                    
                    if is_recording:
                        recorded_data.append({
                            'w': float(q[0]),
                            'x': float(q[1]),
                            'y': float(q[2]),
                            'z': float(q[3])
                        })
                        
        except BlockingIOError:
            await asyncio.sleep(0.001)
        except Exception as e:
            print(f"UDP Error: {e}")
            await asyncio.sleep(0.1)


# ==============================
# WebSocket服务器 - 转发数据给前端
# ==============================
async def handle_client(ws):
    """处理前端WebSocket客户端连接"""
    print("Frontend client connected")
    
    try:
        while True:
            async with imu_lock:
                q = latest_quaternion
            
            if q is not None:
                # 发送四元数给前端
                msg = json.dumps({
                    'type': 'quat',
                    'w': float(q[0]),
                    'x': float(q[1]),
                    'y': float(q[2]),
                    'z': float(q[3])
                })
                await ws.send(msg)
            
            await asyncio.sleep(0.033)  # ~30Hz
            
    except websockets.ConnectionClosed:
        print("Frontend client disconnected")


async def main():
    print(f"========================================")
    print(f"ESP32 IMU Racket Tracker (UDP Mode)")
    print(f"========================================")
    print(f"UDP Port: {UDP_PORT}")
    print(f"Frontend WebSocket: ws://{HOST}:{WS_PORT}")
    
    # 同时运行UDP接收和WebSocket服务器
    await asyncio.gather(
        udp_receiver(),
        websockets.serve(handle_client, HOST, WS_PORT)
    )


if __name__ == "__main__":
    from threading import Thread

    # Run Flask in a separate thread（必须用本脚本启动，不要用 python -m http.server 5000）
    flask_thread = Thread(target=lambda: app.run(host='0.0.0.0', port=5000, debug=False, use_reloader=False))
    flask_thread.daemon = True
    flask_thread.start()
    print("Flask: http://127.0.0.1:5000  （请用浏览器打开此地址，不要用其它方式占 5000 端口）", flush=True)

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")
