#!/usr/bin/env python3
"""KinEcho 模拟设备：在电脑上顶替实物板跑通协议。

设备走的是**设备面**接口，用配对码换一份自己的令牌（服务端只存 sha256）：

    # 0) 先让家长在网页上点"添加设备"，拿到一次性配对码（10 分钟内有效）
    python tools/sim_device.py claim --code ABCD-EFGH

    # 1) 假装设备在待机，长轮询收留言，下载后"播放"（打印长度），然后回报已播
    python tools/sim_device.py listen

    # 2) 假装孩子按了左键：录 2 秒"说话"上传，网页上立刻能看到
    python tools/sim_device.py say --seconds 2

    # 3) 看设备/消息状态（走家长面，需要管理员密码）
    KINECHO_ADMIN_PASSWORD=... python tools/sim_device.py status

环境变量：
    KINECHO_URL            服务端地址（默认 http://127.0.0.1:8000）
    KINECHO_DEVICE         设备名（默认 kinecho）
    KINECHO_TOKEN_FILE     设备令牌缓存（默认 ~/.cache/kinecho/device-token.json）
    KINECHO_ADMIN_PASSWORD 只有 status 命令需要
"""

from __future__ import annotations

import argparse
import http.cookiejar
import io
import json
import math
import os
import pathlib
import random
import struct
import sys
import time
import urllib.error
import urllib.request
import wave

URL = os.environ.get("KINECHO_URL", "http://127.0.0.1:8000").rstrip("/")
DEVICE = os.environ.get("KINECHO_DEVICE", "kinecho")
TOKEN_FILE = pathlib.Path(
    os.environ.get("KINECHO_TOKEN_FILE", pathlib.Path.home() / ".cache/kinecho/device-token.json")
)

# 家庭局域网/自建 VPS 访问不能走系统代理（很多机器设了 HTTP_PROXY）
_NO_PROXY = urllib.request.ProxyHandler({})
_COOKIE_JAR = http.cookiejar.CookieJar()
_WEB = urllib.request.build_opener(_NO_PROXY, urllib.request.HTTPCookieProcessor(_COOKIE_JAR))
_PLAIN = urllib.request.build_opener(_NO_PROXY)


# ------------------------------------------------------------------ 令牌

def load_token() -> str:
    """缓存里取令牌；绑定 URL + 设备名，换服务器不会误用旧令牌。"""
    try:
        data = json.loads(TOKEN_FILE.read_text())
    except (OSError, ValueError):
        return ""
    if data.get("url") != URL or data.get("device") != DEVICE:
        return ""
    return data.get("token") or ""


def save_token(token: str) -> None:
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps({"url": URL, "device": DEVICE, "token": token}))
    os.chmod(TOKEN_FILE, 0o600)


# ------------------------------------------------------------------ HTTP

def call(
    method: str,
    path: str,
    body: bytes | None = None,
    ctype: str = "application/json",
    device_token: str | None = None,
    web: bool = False,
    timeout: float = 60.0,
) -> tuple[int, bytes]:
    req = urllib.request.Request(f"{URL}{path}", data=body, method=method)
    if device_token:
        req.add_header("X-KinEcho-Token", device_token)
    if body is not None:
        req.add_header("Content-Type", ctype)
    opener = _WEB if web else _PLAIN
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def get_json(path: str, device_token: str | None = None, web: bool = False,
             timeout: float = 60.0) -> dict:
    status, body = call("GET", path, device_token=device_token, web=web, timeout=timeout)
    if status != 200:
        raise SystemExit(f"GET {path} -> {status}: {body[:200]!r}")
    return json.loads(body)


def login_web() -> None:
    password = os.environ.get("KINECHO_ADMIN_PASSWORD", "")
    if not password:
        raise SystemExit("status 命令需要 KINECHO_ADMIN_PASSWORD（家长面口令）")
    status, body = call(
        "POST", "/api/v1/session",
        json.dumps({"password": password}).encode(), web=True,
    )
    if status != 200:
        raise SystemExit(f"登录失败 HTTP {status}: {body[:200]!r}")


def require_device_token() -> str:
    token = load_token()
    if not token:
        raise SystemExit("还没有设备令牌，先跑：sim_device.py claim --code <配对码>")
    return token


# ------------------------------------------------------------------ 音频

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


# ------------------------------------------------------------------ 命令

def cmd_claim(args: argparse.Namespace) -> None:
    payload = {"code": args.code, "device": DEVICE, "info": args.info or "sim_device"}
    status, body = call("POST", "/api/v1/devices/claim", json.dumps(payload).encode())
    if status != 201:
        raise SystemExit(f"配对失败 HTTP {status}: {body[:300]!r}")
    data = json.loads(body)
    save_token(data["token"])
    print(f"配对成功：device={data['device']}  令牌已写入 {TOKEN_FILE}")


def cmd_say(args: argparse.Namespace) -> None:
    token = require_device_token()
    wav = make_voice_wav(args.seconds)
    status, body = call(
        "POST", f"/api/v1/device/{DEVICE}/messages", wav, "audio/wav", device_token=token
    )
    print(f"上传 {len(wav)} B -> HTTP {status} {body[:200].decode('utf-8', 'replace')}")


def cmd_listen(args: argparse.Namespace) -> None:
    """设备主循环：长轮询 -> 下载 -> "播放" -> 回报。"""
    token = require_device_token()
    cursor = 0
    print(f"[sim] 设备 {DEVICE} 开始长轮询 {URL}（Ctrl-C 退出）")
    while True:
        try:
            data = get_json(
                f"/api/v1/device/{DEVICE}/inbox?wait={args.wait}&after={cursor}",
                device_token=token,
                timeout=args.wait + 15,
            )
        except SystemExit as exc:
            print(f"[sim] {exc}，2 秒后重试")
            time.sleep(2)
            continue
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
            status, audio = call("GET", msg["audio_url"], device_token=token, timeout=30)
            if status != 200:
                print(f"[sim] 下载 #{msg['id']} 失败：HTTP {status}")
                continue
            print(f"[sim] 收到 #{msg['id']}  {len(audio) / 1024:.0f} KB  "
                  f"{msg['duration_ms'] / 1000:.1f}s  「播放」中…")
            time.sleep(min(2.0, msg["duration_ms"] / 1000))  # 假装在放音
            status, _ = call(
                "POST", f"/api/v1/device/{DEVICE}/messages/{msg['id']}/played",
                device_token=token,
            )
            print(f"[sim] 回报已播 #{msg['id']} -> HTTP {status}")


def cmd_status(args: argparse.Namespace) -> None:
    login_web()
    print(json.dumps(get_json("/api/v1/devices", web=True), ensure_ascii=False, indent=2))
    print(json.dumps(get_json("/api/v1/messages?limit=10", web=True), ensure_ascii=False, indent=2))


def cmd_pair_code(args: argparse.Namespace) -> None:
    """代替家长在网页上点"添加设备"。"""
    login_web()
    status, body = call("POST", "/api/v1/devices/pair_code", b"", "application/json", web=True)
    if status != 200:
        raise SystemExit(f"HTTP {status}: {body[:200]!r}")
    data = json.loads(body)
    print(f"配对码：{data['code']}（{data['ttl_s']} 秒内有效，只能用一次）")


def cmd_revoke(args: argparse.Namespace) -> None:
    login_web()
    status, body = call("DELETE", f"/api/v1/devices/{DEVICE}", web=True)
    print(f"吊销 HTTP {status} {body[:200].decode('utf-8', 'replace')}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="KinEcho 模拟设备")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("claim", help="用配对码换设备令牌")
    p.add_argument("--code", required=True, help="家长网页上拿到的配对码，形如 ABCD-EFGH")
    p.add_argument("--info", default="", help="设备描述，会存进服务端")
    p.set_defaults(func=cmd_claim)

    p = sub.add_parser("listen", help="长轮询、下载、回报已播")
    p.add_argument("--wait", type=int, default=20, help="长轮询挂起秒数")
    p.set_defaults(func=cmd_listen)

    p = sub.add_parser("say", help="上传一条合成的测试语音（模拟孩子按左键）")
    p.add_argument("--seconds", type=float, default=2.0)
    p.set_defaults(func=cmd_say)

    p = sub.add_parser("status", help="打印设备状态与最近消息（家长面）")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("pair-code", help="生成配对码（家长面）")
    p.set_defaults(func=cmd_pair_code)

    p = sub.add_parser("revoke", help="吊销本设备令牌（家长面）")
    p.set_defaults(func=cmd_revoke)

    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
