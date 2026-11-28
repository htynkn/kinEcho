#!/usr/bin/env python3
"""开机即抓：死等串口释放，抢在复位后第一时间抓 log（保留启动前几行）。"""
import serial, sys, time

dur = float(sys.argv[1]) if len(sys.argv) > 1 else 20.0
out = sys.argv[2] if len(sys.argv) > 2 else '/tmp/boot.log'

s = None
for _ in range(200):          # 最多等 10 s 拿端口
    try:
        s = serial.Serial('/dev/ttyUSB0', 115200, timeout=0.05)
        break
    except Exception:
        time.sleep(0.05)
if s is None:
    print("!! 端口一直占用")
    sys.exit(1)

s.reset_input_buffer()
f = open(out, 'wb', buffering=0)
t0 = time.time(); n = 0
while time.time() - t0 < dur:
    d = s.read(4096)
    if d:
        f.write(d); n += len(d)
f.close(); s.close()
print(f"[captured {n} bytes -> {out}]")
