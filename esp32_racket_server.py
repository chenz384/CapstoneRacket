# esp32_racket_server.py
# 从UDP读取ESP32的6轴IMU数据，进行传感器融合后转发给前端

import asyncio
import json
import math
import time
import threading
import numpy as np
import websockets

from flask import Flask, send_file, jsonify, request

# Flask app for serving web page and calibration API
app = Flask(__name__)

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
BETA = 0.05

# ==============================
# 全局数据缓存
# ==============================
latest_quaternion = None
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

# ==============================
# Flask routes for web UI and calibration API
# ==============================
@app.route('/')
def index():
    return send_file('index_v5.html')

@app.route('/calibrate', methods=['POST'])
def calibrate():
    global calibrating, cal_count, calibration_samples
    with calib_lock:
        calibrating = True
        cal_count = 0
        calibration_samples = []
    return jsonify({"status": "calibrating", "message": "Keep sensor still for 2 seconds"})

@app.route('/calibration-status')
def calibration_status():
    with calib_lock:
        is_calibrating = calibrating
    return jsonify({"calibrating": is_calibrating})

@app.route('/start-recording', methods=['POST'])
def start_recording():
    global recording, recorded_data
    with record_lock:
        recording = True
        recorded_data = []
    return jsonify({"status": "recording", "message": "Recording started"})

@app.route('/stop-recording', methods=['POST'])
def stop_recording():
    global recording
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
    
    def update(self, gyro, accel):
        q = self.q.copy()
        gx, gy, gz = gyro
        ax, ay, az = accel
        
        norm = math.sqrt(ax*ax + ay*ay + az*az)
        if norm == 0:
            return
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
        
        q0 += (qDot1 - self.beta * s0) * self.sample_period
        q1 += (qDot2 - self.beta * s1) * self.sample_period
        q2 += (qDot3 - self.beta * s2) * self.sample_period
        q3 += (qDot4 - self.beta * s3) * self.sample_period
        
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
def imu_to_quaternion(ax, ay, az, gx, gy, gz):
    """将6轴IMU数据转换为四元数"""
    
    # 先应用校准偏移
    ax = ax - ax_offset
    ay = ay - ay_offset
    az = az - az_offset
    gx = gx - gx_offset
    gy = gy - gy_offset
    gz = gz - gz_offset
    
    # 转换陀螺仪单位: deg/s -> rad/s
    gyro_rad = np.array([gx * math.pi / 180.0, gy * math.pi / 180.0, gz * math.pi / 180.0])
    
    # 归一化加速度计: 原始值 / 16384 = g值 (MPU6050 2g范围)
    accel = np.array([ax / 16384.0, ay / 16384.0, az / 16384.0])
    
    # 限制范围防止异常值
    accel = np.clip(accel, -3.0, 3.0)
    
    # 使用Madgwick滤波器更新四元数
    q = madgwick.update(gyro_rad, accel)
    
    return q


# ==============================
# UDP接收任务 - 独立运行
# ==============================
def parse_imu_data(data_str):
    """解析ESP32发来的IMU数据字符串"""
    try:
        parts = data_str.split(',')
        if len(parts) == 6:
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

    global latest_quaternion, ax_offset, ay_offset, az_offset, gx_offset, gy_offset, gz_offset

    # 初始化校准变量 - 默认不校准，等按钮触发
    calibrating = False
    cal_count = 0
    calibration_samples = []
    
    while True:
        try:
            data, addr = sock.recvfrom(1024)
            data_str = data.decode('utf-8', errors='ignore').strip()
            
            # 调试：打印收到的数据
            print(f"ESP32: {data_str}")
            
            # 解析IMU数据
            imu_data = parse_imu_data(data_str)
            if imu_data:
                ax, ay, az, gx, gy, gz = imu_data
                
                # 校准阶段：收集静止时的偏移量
                with calib_lock:
                    is_calibrating = calibrating
                
                if is_calibrating:
                    calibration_samples.append((ax, ay, az, gx, gy, gz))
                    cal_count += 1
                    print(f"Calibrating: {cal_count}/{CALIBRATION_COUNT}")
                    
                    if cal_count >= CALIBRATION_COUNT:
                        # 计算加速度计平均值作为偏移
                        ax_mean = sum(s[0] for s in calibration_samples) / len(calibration_samples)
                        ay_mean = sum(s[1] for s in calibration_samples) / len(calibration_samples)
                        az_mean = sum(s[2] for s in calibration_samples) / len(calibration_samples)
                        
                        # 计算陀螺仪平均值作为偏移
                        gx_mean = sum(s[3] for s in calibration_samples) / len(calibration_samples)
                        gy_mean = sum(s[4] for s in calibration_samples) / len(calibration_samples)
                        gz_mean = sum(s[5] for s in calibration_samples) / len(calibration_samples)
                        
                        # 校准逻辑：加速度计假设静止时水平放置，ax≈0, ay≈0, az≈16384 (1g)
                        ax_offset = ax_mean
                        ay_offset = ay_mean
                        az_offset = az_mean - 16384  # az减去1g
                        
                        # 陀螺仪偏移：静止时应该为0
                        gx_offset = gx_mean
                        gy_offset = gy_mean
                        gz_offset = gz_mean
                        
                        print(f"Calibration done! Accel offsets: ax={ax_offset:.0f}, ay={ay_offset:.0f}, az={az_offset:.0f}")
                        print(f"Calibration done! Gyro offsets: gx={gx_offset:.0f}, gy={gy_offset:.0f}, gz={gz_offset:.0f}")
                        with calib_lock:
                            calibrating = False
                        calibration_samples = []  # 清空校准数据
                    
                    continue  # 校准期间不发送数据
                
                # 转换为四元数（包含校准和归一化）
                q = imu_to_quaternion(ax, ay, az, gx, gy, gz)
                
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

    # Run Flask in a separate thread
    flask_thread = Thread(target=lambda: app.run(host='0.0.0.0', port=5000, debug=False, use_reloader=False))
    flask_thread.daemon = True
    flask_thread.start()
    print("Flask web server running on http://localhost:5000")

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")
