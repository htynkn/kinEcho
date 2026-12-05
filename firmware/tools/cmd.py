#!/usr/bin/env python3
"""往板子串口发一条 CLI 命令并打印回显（配网/调试用）。

板子上的命令是 `kinecho ...`（见 firmware/kinecho_check/ap/ke_cli.h）。
UART 上挂着的是 CP 核的 shell，它只把 `ap_cmd <命令>` 转给 AP，所以本工具
默认会把 `kinecho ...` 自动加上 `ap_cmd ` 前缀（要原样发用 --raw）：

    python3 tools/cmd.py "kinecho show"
    python3 tools/cmd.py "kinecho wifi MyWiFi mypassword"
    python3 tools/cmd.py "kinecho host kinecho.example.com 443"
    python3 tools/cmd.py "kinecho claim ABCD-EFGH" --wait 10
    python3 tools/cmd.py "kinecho reset"
    python3 tools/cmd.py "log 1 4" --raw        # 直接发给 CP shell（不要前缀）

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
    parser.add_argument("--raw", action="store_true",
                        help="原样发给 CP shell（默认会给 kinecho 命令自动加 ap_cmd 前缀）")
    args = parser.parse_args(argv)

    command = args.command
    if not args.raw and command.lstrip().startswith("kinecho"):
        command = "ap_cmd " + command.lstrip()

    try:
        port = serial.Serial(args.port, args.baud, timeout=0.2)
    except serial.SerialException as exc:
        sys.exit(f"打不开串口 {args.port}：{exc}")

    try:
        port.dtr = False
        port.rts = False
        port.reset_input_buffer()
        port.write(command.encode("utf-8") + b"\r\n")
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
