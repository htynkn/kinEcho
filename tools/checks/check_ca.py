#!/usr/bin/env python3
"""校验内置的 TLS 信任锚（firmware/kinecho_check/ap/ke_ca.c）。

为什么要进 CI：这是我差点写错的地方 —— 曾经凭记忆写了一张根证书的 SHA-256，
和实际证书对不上。内置根证书错了，症状是"设备连不上服务器"，而且日志只报
`证书校验失败`，非常难查。

这里做三件事（只用标准库）：
  1. 从 C 字面量还原 PEM —— 字面量拼接/转义出错会在这里露馅
  2. 必须能解析成 N 张证书
  3. 每张证书的 SHA-256 必须等于 EXPECTED 里钉住的值
     （换根证书时：同时改 ke_ca.c 和这里的 EXPECTED，并在 PR 里写清理由）

用法： python3 tools/checks/check_ca.py
"""

from __future__ import annotations

import hashlib
import pathlib
import re
import ssl
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / "firmware/kinecho_check/ap/ke_ca.c"

# 内置根的 SHA-256。这两个值与 Debian/Ubuntu ca-certificates 包里
# ISRG_Root_X1.crt / ISRG_Root_X2.crt 逐字节一致。
EXPECTED = [
    ("ISRG Root X1",
     "96bcec06264976f37460779acf28c5a7cfe8a3c0aae11a8ffcee05c0bddf08c6"),
    ("ISRG Root X2",
     "69729b8e15a86efc177a57afb7171dfc64add28c2fca8cf1507e34453ccb1470"),
]


def extract_c_string(path: pathlib.Path, symbol: str) -> str:
    src = path.read_text(encoding="utf-8")
    try:
        start = src.index(f"{symbol}[] =")
    except ValueError:
        sys.exit(f"!! 在 {path.name} 里找不到 {symbol}[] = 定义")

    block = src[start:]
    end = block.index('";\n')
    block = block[: end + 2]

    parts = re.findall(r'"((?:[^"\\]|\\.)*)"', block)
    if not parts:
        sys.exit(f"!! {symbol} 里没有字符串字面量")

    return "".join(p.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
                   for p in parts)


def main() -> int:
    if not SRC.exists():
        sys.exit(f"!! 找不到 {SRC}")

    pem = extract_c_string(SRC, "ke_ca_public_pem")
    print(f"内置信任锚：{len(pem)} 字节")

    if not pem.endswith("\n"):
        print("!! PEM 末尾没有换行，mbedtls 解析可能失败")
        return 1

    blocks = re.findall(
        r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", pem, re.S)
    if len(blocks) != len(EXPECTED):
        print(f"!! 证书张数不对：{len(blocks)}，期望 {len(EXPECTED)}")
        return 1

    problems: list[str] = []
    for i, block in enumerate(blocks):
        try:
            der = ssl.PEM_cert_to_DER_cert(block + "\n")
        except Exception as exc:  # noqa: BLE001 - 这里的异常类型随 Python 版本变
            problems.append(f"第 {i} 张证书无法解析：{exc}")
            continue
        digest = hashlib.sha256(der).hexdigest()
        name, want = EXPECTED[i]
        status = "ok" if digest == want else "不匹配"
        print(f"  [{i}] {name}: {digest}  {status}")
        if digest != want:
            problems.append(
                f"第 {i} 张证书指纹不匹配\n    实际 {digest}\n    期望 {want}\n"
                f"    （如果是故意换根：同步更新 ke_ca.c 和本脚本的 EXPECTED）")

    # 两张证书之间必须能正常分隔（"END" 后面紧跟下一张的 "BEGIN" 才算拼接正常）
    if pem.count("-----BEGIN CERTIFICATE-----") != pem.count("-----END CERTIFICATE-----"):
        problems.append("BEGIN/END 数量不一致，字面量拼错了")

    if problems:
        print("\n信任锚检查未通过：")
        for p in problems:
            print(f"  - {p}")
        return 1

    print("信任锚检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
