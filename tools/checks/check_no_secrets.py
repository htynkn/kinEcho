#!/usr/bin/env python3
"""仓库卫生检查：私密文件不能进 git，已知泄露过的字面量不能回来。

背景：这个仓库曾经把真实的 Wi-Fi SSID/口令和内网 IP 写死在源码里并提交过。
工作区清理容易，**回退难**，所以加一道 CI 门：

  1. 这些路径/后缀绝不能被 tracked（ke_local.h、.env.local、certs/、data/、*.pem、*.key）
  2. 已知泄露过的具体字面量不能重新出现
  3. 不要把口令写死在脚本/配置里（`KINECHO_ADMIN_PASSWORD='真口令'` 这种）

只看被 git 跟踪的文件，`git ls-files`。用法：

    python3 tools/checks/check_no_secrets.py
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]

# 1) 绝不能进 git 的路径（gitignore 之外再加一道门，防有人 git add -f）
FORBIDDEN_PATHS = [
    re.compile(r"(^|/)ke_local\.h$"),
    re.compile(r"(^|/)\.env(\.local)?$"),
    re.compile(r"(^|/)server/certs/"),
    re.compile(r"(^|/)server/data/"),
    re.compile(r"\.pem$"),
    re.compile(r"\.key$"),
    re.compile(r"\.wav$"),
]

# 2) 历史里泄露过的具体值（出现即失败）
FORBIDDEN_LITERALS = [
    "sdxsdxsdxsdx",      # 旧 Wi-Fi 口令
    "315home",           # 旧 Wi-Fi SSID
    "192.168.31.48",     # 旧内网 IP（服务器地址）
    "dev-token",         # 早期共享口令默认值
]

# 3) 看起来像"把真口令写进脚本/配置"
SUSPICIOUS = [
    re.compile(r"KINECHO_ADMIN_PASSWORD\s*=\s*['\"]?[A-Za-z0-9+/=_-]{12,}"),
]

# 允许出现的例外（文档里讲"为什么会泄露"时必然会提到旧值）
ALLOW_PATHS = {
    "tools/checks/check_no_secrets.py",   # 本脚本自己的黑名单
}

SKIP_SUFFIX = {".step", ".stl", ".bin", ".png", ".jpg", ".jpeg", ".gif", ".zip"}
MAX_BYTES = 2 * 1024 * 1024


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit("!! git ls-files 失败，这里需要在 git 仓库里跑")
    return [line for line in out.stdout.splitlines() if line]


def main() -> int:
    problems: list[str] = []

    files = tracked_files()
    print(f"被跟踪的文件：{len(files)} 个")

    for path in files:
        for pattern in FORBIDDEN_PATHS:
            if pattern.search(path):
                problems.append(f"[私密文件被跟踪] {path}  匹配 {pattern.pattern}")
                break

    for path in files:
        if path in ALLOW_PATHS:
            continue
        if pathlib.Path(path).suffix.lower() in SKIP_SUFFIX:
            continue
        full = ROOT / path
        try:
            if full.stat().st_size > MAX_BYTES:
                continue
            text = full.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue    # 二进制文件跳过

        for needle in FORBIDDEN_LITERALS:
            if needle in text:
                line = next((i for i, ln in enumerate(text.splitlines(), 1)
                             if needle in ln), 0)
                problems.append(f"[已知私密字面量] {path}:{line} 含 {needle!r}")

        for pattern in SUSPICIOUS:
            for match in pattern.finditer(text):
                line = text[: match.start()].count("\n") + 1
                problems.append(f"[疑似硬编码口令] {path}:{line}  {match.group(0)[:40]}")

    if problems:
        print("\n卫生检查未通过：")
        for p in problems:
            print(f"  - {p}")
        print("\n私密信息请放 firmware/kinecho_check/ap/ke_local.h 或 server/.env.local"
              "（两者都在 .gitignore 里），或用串口/配网页下发。")
        return 1

    print("卫生检查通过：没有私密文件被跟踪，没有已知泄露字面量")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
