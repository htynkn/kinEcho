#!/usr/bin/env python3
"""KinEcho 模拟设备：在电脑上顶替实物板跑通协议。

用法：
    # 1) 假装设备在待机，长轮询收留言，下载后"播放"（打印长度），然后回报已播
    python tools/sim_device.py listen

    # 2) 假装孩子按了左键：录 2 秒"说话"上传，网页上立刻能看到
    python tools/sim_device.py say --seconds 2

    # 3) 看设备/消息状态
    python tools/sim_device.py status

环境变量：
    KINECHO_URL     服务端地址（默认 http://127.0.0.1:8000）
    KINECHO_TOKEN   访问口令（默认 dev-token）
    KINECHO_DEVICE  设备名（默认 kinecho）
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import random
import struct
import sys
import time
import urllib.error
import urllib.request
import wave

URL = os.environ.get("KINECHO_URL", "http://127.0.0.1:8000").rstrip("/")
TOKEN = os.environ.get("KINECHO_TOKEN", "dev-token")
DEVICE = os.environ.get("KINECHO_DEVICE", "kinecho")


def request(method: str, path: str, body: bytes | None = None, ctype: str = "application/json",
            timeout: float = 60.0) -> tuple[int, bytes]:
    req = urllib.request.Request(f"{URL}{path}", data=body, method=method)
    req.add_header("Authorization", f"Bearer {TOKEN}")
    if body is not None:
        req.add_header("Content-Type", ctype)
    # 家庭局域网访问不能走系统代理（很多机器设了 HTTP_PROXY，会把 192.168.x.x 也代理走）
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def get_json(path: str, timeout: float = 60.0) -> dict:
    status, body = request("GET", path, timeout=timeout)
    if status != 200:
        raise SystemExit(f"GET {path} -> {status}: {body[:200]!r}")
    return json.loads(body)


def make_voice_wav(seconds: float, sample_rate: int = 16000) -> bytes:
    """合成一段"啊——"的人声感测试音（带颤音和包络），方便人耳分辨。"""
    n = int(seconds * sample_rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n):
            t = i / sample_rate
            f0 = 180 + 12 * math.sin(2 * math.pi * 3.1 * t)
            # 谐波堆叠 + 缓慢起落包络 + 轻噪声
            v = (math.sin(2 * math.pi * f0 * t)
                 + 0.4 * math.sin(2 * math.pi * 2 * f0 * t)
                 + 0.2 * math.sin(2 * math.pi * 3 * f0 * t)
                 + 0.05 * random.uniform(-1, 1))
            env = min(1.0, t / 0.15, (seconds - t) / 0.2)
            frames += struct.pack("<h", int(max(-1.0, min(1.0, 0.45 * v * env)) * 32000))
        w.writeframes(bytes(frames))
    return buf.getvalue()


def cmd_say(args: argparse.Namespace) -> None:
    wav = make_voice_wav(args.seconds)
    status, body = request("POST", f"/api/v1/messages?direction=up&device={DEVICE}", wav, "audio/wav")
    print(f"上传 {len(wav)} B -> HTTP {status} {body[:200].decode('utf-8', 'replace')}")


def cmd_listen(args: argparse.Namespace) -> None:
    """设备主循环：长轮询 -> 下载 -> "播放" -> 回报。"""
    cursor = 0
    print(f"[sim] 设备 {DEVICE} 开始长轮询 {URL}（Ctrl-C 退出）")
    while True:
        try:
            data = get_json(
                f"/api/v1/device/{DEVICE}/inbox?wait={args.wait}&after={cursor}",
                timeout=args.wait + 15,
            )
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            print(f"[sim] 连不上服务端：{exc}，2 秒后重试")
            time.sleep(2)
            continue

        msgs = data.get("messages") or []
        if not msgs:
            print(f"[sim] {time.strftime('%H:%M:%S')} 无新留言（挂起 {data.get('wait_ms', 0)} ms）")
            continue

        for msg in msgs:
            cursor = max(cursor, msg["id"])
            status, audio = request("GET", msg["audio_url"], timeout=30)
            if status != 200:
                print(f"[sim] 下载 #{msg['id']} 失败：HTTP {status}")
                continue
            print(f"[sim] 收到 #{msg['id']}  {len(audio) / 1024:.0f} KB  "
                  f"{msg['duration_ms'] / 1000:.1f}s  「播放」中…")
            time.sleep(min(2.0, msg["duration_ms"] / 1000))  # 假装在放音
            status, _ = request("POST", f"/api/v1/messages/{msg['id']}/played")
            print(f"[sim] 回报已播 #{msg['id']} -> HTTP {status}")


def cmd_status(args: argparse.Namespace) -> None:
    print(json.dumps(get_json("/api/v1/status"), ensure_ascii=False, indent=2))
    print(json.dumps(get_json("/api/v1/messages?limit=10"), ensure_ascii=False, indent=2))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="KinEcho 模拟设备")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("listen", help="长轮询、下载、回报已播")
    p.add_argument("--wait", type=int, default=20, help="长轮询挂起秒数")
    p.set_defaults(func=cmd_listen)

    p = sub.add_parser("say", help="上传一条合成的测试语音（模拟孩子按左键）")
    p.add_argument("--seconds", type=float, default=2.0)
    p.set_defaults(func=cmd_say)

    p = sub.add_parser("status", help="打印设备状态与最近消息")
    p.set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
