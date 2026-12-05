#!/usr/bin/env python3
"""串口日志监视：抓指定秒数到文件，并实时打印。不接管道，避免占死端口。

用法: python3 mon.py [秒数] [输出文件] [波特率]
"""
import serial, sys, time

dur  = float(sys.argv[1]) if len(sys.argv) > 1 else 30
out  = sys.argv[2] if len(sys.argv) > 2 else '/tmp/mon.log'
baud = int(sys.argv[3]) if len(sys.argv) > 3 else 115200

s = serial.Serial('/dev/ttyUSB0', baud, timeout=0.3)
s.dtr = False; s.rts = False
s.reset_input_buffer()

f = open(out, 'w', buffering=1)
t0 = time.time(); n = 0
try:
    while time.time() - t0 < dur:
        d = s.read(4096)
        if d:
            t = d.decode('utf-8', 'replace')
            f.write(t)
            sys.stdout.write(t)
            sys.stdout.flush()
            n += len(d)
finally:
    s.close(); f.close()
print(f"\n[captured {n} bytes -> {out}]")
