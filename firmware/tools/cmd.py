#!/usr/bin/env python3
"""往板子串口发一条 CLI 命令并打印回显（配网/调试用）。

板子上的命令是 `kinecho ...`（见 firmware/kinecho_check/ap/ke_cli.h）：

    python3 tools/cmd.py "kinecho show"
    python3 tools/cmd.py "kinecho wifi MyWiFi mypassword"
    python3 tools/cmd.py "kinecho host kinecho.example.com 443"
    python3 tools/cmd.py "kinecho claim ABCD-EFGH" --wait 10
    python3 tools/cmd.py "kinecho reset"

为什么不用把口令写进固件：串口写的是设备 easyflash 里的配置区，
不进源码、不进 git、也不进编译产物。换 Wi-Fi/换服务器都不用重新编译。

环境变量：
    KINECHO_PORT  串口设备（默认 /dev/ttyUSB0）
    KINECHO_BAUD  波特率（默认 115200）
"""

from __future__ import annotations

import argparse
import os
import sys
import time

try:
    import serial
except ImportError:
    sys.exit("缺少 pyserial：pip install pyserial（或复用 platformio 的 venv）")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="往 KinEcho 串口发一条 CLI 命令")
    parser.add_argument("command", help='要发的命令，例如 "kinecho show"')
    parser.add_argument("--port", default=os.environ.get("KINECHO_PORT", "/dev/ttyUSB0"))
    parser.add_argument("--baud", type=int, default=int(os.environ.get("KINECHO_BAUD", "115200")))
    parser.add_argument("--wait", type=float, default=3.0, help="读回显的秒数（claim 建议 10）")
    args = parser.parse_args(argv)

    try:
        port = serial.Serial(args.port, args.baud, timeout=0.2)
    except serial.SerialException as exc:
        sys.exit(f"打不开串口 {args.port}：{exc}")

    try:
        port.dtr = False
        port.rts = False
        port.reset_input_buffer()
        port.write(args.command.encode("utf-8") + b"\r\n")
        port.flush()

        deadline = time.time() + args.wait
        while time.time() < deadline:
            data = port.read(4096)
            if data:
                sys.stdout.write(data.decode("utf-8", "replace"))
                sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        port.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
