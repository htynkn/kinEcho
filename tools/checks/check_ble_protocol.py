#!/usr/bin/env python3
"""校验「App 蓝牙协议 ↔ 固件 GATT 服务」是否还一致。

为什么需要它
------------------------------------------------------------------
蓝牙配置的协议散落在两处：固件（C 枚举/UUID）和 App（TypeScript 常量）。
两边任何一边改了数字而另一边没改，现象是"App 连上了但点了没反应"——
没有日志、没有报错，最难查。这个脚本把两边解析出来直接对比。

检查项：
  1. 服务/特征的 16 bit UUID 一致；
  2. 命令 op 编号一致（名字也必须对得上）；
  3. 状态编号一致。

用法： python3 tools/checks/check_ble_protocol.py
"""

from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
FW_H = ROOT / "firmware/kinecho_check/ap/ke_ble.h"
FW_C = ROOT / "firmware/kinecho_check/ap/ke_ble.c"
APP_TS = ROOT / "app/src/ble/protocol.ts"

UUID_CHARS = {
    "SVC": "SERVICE_UUID",
    "REQ": "REQ_UUID",
    "STATE": "STATE_UUID",
    "INFO": "INFO_UUID",
    "RESULT": "RESULT_UUID",
    "LOG": "LOG_UUID",
}


def parse_fw_enum(text: str, prefix: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for name, value in re.findall(rf"\b{prefix}(\w+)\s*=\s*(\d+)", text):
        out[name] = int(value)
    return out


def main() -> int:
    problems: list[str] = []

    fw_h = FW_H.read_text()
    fw_c = FW_C.read_text()
    ts = APP_TS.read_text()

    # 1. UUID
    fw_uuids = {
        key: int(m, 16)
        for key, m in re.findall(r"#define KE_BLE_(\w+)_UUID\s+0x([0-9A-Fa-f]+)", fw_c)
        if key in UUID_CHARS
    }
    for key, ts_name in UUID_CHARS.items():
        fw_val = fw_uuids.get(key)
        m = re.search(rf"export const {ts_name} = `0000([0-9a-fA-F]{{4}})", ts)
        if fw_val is None:
            problems.append(f"固件里找不到 KE_BLE_{key}_UUID")
        elif not m:
            problems.append(f"App 里找不到 {ts_name}")
        elif int(m.group(1), 16) != fw_val:
            problems.append(
                f"{ts_name} 不一致：固件 0x{fw_val:04X} / App 0x{int(m.group(1), 16):04X}"
            )

    # 2. 命令 op
    fw_ops = parse_fw_enum(fw_h, "KE_BLE_OP_")
    # NONE 只是 C 枚举的占位（0），App 没有它很正常
    fw_ops.pop("NONE", None)
    # App 侧：OP = { SET_WIFI: 1, ... }
    m = re.search(r"export const OP = \{(.*?)\} as const;", ts, re.S)
    app_ops = (
        {name: int(val) for name, val in re.findall(r"(\w+):\s*(\d+)", m.group(1))} if m else {}
    )
    if set(fw_ops) != set(app_ops):
        problems.append(f"op 名单不一致：固件 {sorted(fw_ops)} / App {sorted(app_ops)}")
    for name in sorted(set(fw_ops) & set(app_ops)):
        if fw_ops[name] != app_ops[name]:
            problems.append(f"op {name} 编号不一致：固件 {fw_ops[name]} / App {app_ops[name]}")

    # 3. 状态
    fw_states = parse_fw_enum(fw_h, "KE_BLE_ST_")
    m = re.search(r"export const STATE = \{(.*?)\} as const;", ts, re.S)
    app_states = (
        {name: int(val) for name, val in re.findall(r"(\w+):\s*(\d+)", m.group(1))} if m else {}
    )
    if set(fw_states) != set(app_states):
        problems.append(f"状态名单不一致：固件 {sorted(fw_states)} / App {sorted(app_states)}")
    for name in sorted(set(fw_states) & set(app_states)):
        if fw_states[name] != app_states[name]:
            problems.append(f"状态 {name} 不一致：固件 {fw_states[name]} / App {app_states[name]}")

    if problems:
        print("蓝牙协议不一致：")
        for p in problems:
            print(f"  - {p}")
        return 1

    print(
        f"蓝牙协议一致：{len(fw_uuids)} 个 UUID、{len(fw_ops)} 个命令、{len(fw_states)} 个状态"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
