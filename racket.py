# server.py
import asyncio
import json
import math
import time

import numpy as np
import websockets

HOST = "localhost"
PORT = 8765
# 优化点：降为 60Hz，网页显示的极限通常就是 60帧，发太快没意义且浪费性能
SEND_HZ = 60  

# ----------------------------
# Quaternion utils (w,x,y,z)
# ----------------------------
def quat_mul(q, r):
    w1, x1, y1, z1 = q
    w2, x2, y2, z2 = r
    return np.array([
        w1*w2 - x1*x2 - y1*y2 - z1*z2,
        w1*x2 + x1*w2 + y1*z2 - z1*y2,
        w1*y2 - x1*z2 + y1*w2 + z1*x2,
        w1*z2 + x1*y2 - y1*x2 + z1*w2,
    ], dtype=float)

def quat_norm(q):
    n = np.linalg.norm(q)
    if n < 1e-12:
        return np.array([1.0, 0.0, 0.0, 0.0], dtype=float)
    return q / n

def axis_angle_to_quat(axis, angle):
    axis = np.asarray(axis, dtype=float)
    axis_n = np.linalg.norm(axis)
    if axis_n < 1e-12:
        return np.array([1.0, 0.0, 0.0, 0.0], dtype=float)
    axis = axis / axis_n
    s = math.sin(angle/2)
    return np.array([math.cos(angle/2), axis[0]*s, axis[1]*s, axis[2]*s], dtype=float)

# ----------------------------
# Simulated swing
# ----------------------------
def simulated_racket_quat(t):
    yaw   = 1.2*math.sin(2*math.pi*0.35*t) + 0.2*math.sin(2*math.pi*0.9*t)
    pitch = 0.8*math.sin(2*math.pi*0.55*t + 0.6)
    roll  = 0.6*math.sin(2*math.pi*0.45*t + 1.1)

    qy = axis_angle_to_quat([0, 1, 0], yaw)
    qx = axis_angle_to_quat([1, 0, 0], pitch)
    qz = axis_angle_to_quat([0, 0, 1], roll)

    q = quat_mul(qy, quat_mul(qx, qz))
    return quat_norm(q)

async def handler(ws):
    print("Client connected")
    t0 = time.time()
    period = 1.0 / SEND_HZ

    try:
        while True:
            t = time.time() - t0
            q = simulated_racket_quat(t)  # (w,x,y,z)

            # Send JSON
            msg = {
                "type": "quat",
                "w": float(q[0]),
                "x": float(q[1]),
                "y": float(q[2]),
                "z": float(q[3]),
                "t": t,
            }
            await ws.send(json.dumps(msg))
            await asyncio.sleep(period)
    except websockets.ConnectionClosed:
        print("Client disconnected")

async def main():
    print(f"WebSocket running at ws://{HOST}:{PORT} (Rate: {SEND_HZ}Hz)")
    async with websockets.serve(handler, HOST, PORT):
        await asyncio.Future()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")