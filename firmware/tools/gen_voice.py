#!/usr/bin/env python3
"""生成固件里的中文语音提示（TTS → 16 kHz 单声道 → IMA ADPCM → C 数组）。

为什么要预生成而不是上板合成
------------------------------------------------------------------
BK7258 没有可用的离线 TTS，云端 TTS 又要联网+额外时延；而提示语只有十来句、
每句一两秒，最好的办法是**离线合成一次，编进固件**——开机不联网也能说话。

为什么是 IMA ADPCM（4 bit）
------------------------------------------------------------------
16 kHz/16 bit 原始 PCM 是 32 KB/s，十几句就要 500 KB，直接顶爆 AP 分区；
IMA ADPCM 是 8 KB/s，体积只有 1/4，解码只要一张 89 项的步长表，对语音足够。

用法
------------------------------------------------------------------
    pip install edge-tts              # 合成（需要网络，只在生成素材时用）
    sudo apt install ffmpeg          # 转码

    ./gen_voice.py                   # 重新生成 ap/ke_voice_data.c + ke_voice_ids.h
    ./gen_voice.py --list            # 只看清单和体积，不写文件

产物入库（编译不需要网络/不需要 edge-tts）；改了文案才需要重跑。
"""

from __future__ import annotations

import argparse
import hashlib
import math
import pathlib
import shutil
import struct
import subprocess
import sys
import wave

ROOT = pathlib.Path(__file__).resolve().parents[2]          # 仓库根
AP = ROOT / "firmware/kinecho_check/ap"
CACHE = pathlib.Path(__file__).resolve().parent / ".voice_cache"

SAMPLE_RATE = 16000
TARGET_PEAK = 0.85

# 文案即产品文案：括号里的 id 就是固件里的枚举名 KE_VOICE_<ID>
#   id                   台词                                   语速
PROMPTS: list[tuple[str, str, str]] = [
    ("NET_CONNECTING", "正在连接网络", "+8%"),
    ("NET_OK",         "网络已连接", "+8%"),
    ("NET_FAIL",       "网络连不上，正在重试", "+8%"),
    ("SETUP",          "进入蓝牙配置模式，请打开小伴音盒应用", "+8%"),
    ("PAIRED",         "配对成功", "+8%"),
    ("UNPAIRED",       "还没有配对，请同时按住两个按键五秒", "+8%"),
    ("NEW_MSG",        "你有一条新消息", "+8%"),
    ("SAY",            "请在滴声后说话", "+8%"),
    ("SENT",           "消息已经发送", "+8%"),
    ("SEND_FAIL",      "发送失败，请再说一次", "+8%"),
    ("NO_NET",         "网络还没连上，请稍后再试", "+8%"),
    ("READY",          "按住左边按键说话，拍一下右边按键收听", "+8%"),
]

# ---------------------------------------------------------------- IMA ADPCM

STEP_TABLE = [
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31,
    34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143,
    157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658,
    724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024,
    3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
    15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
]
INDEX_TABLE = [-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8]


def _adpcm_step(code: int, step: int, pred: int, index: int) -> tuple[int, int]:
    """一步 IMA ADPCM 还原：给定 4 bit code，返回 (新预测值, 新步长索引)。"""
    diff = step >> 3
    if code & 4:
        diff += step
    if code & 2:
        diff += step >> 1
    if code & 1:
        diff += step >> 2
    pred += -diff if code & 8 else diff
    pred = max(-32768, min(32767, pred))
    index = max(0, min(88, index + INDEX_TABLE[code]))
    return pred, index


def adpcm_encode(samples: list[int]) -> bytes:
    """连续流 IMA ADPCM（没有块头）：预测器和步长索引跨样点延续。

    编码不抄"diff/step 取整"那种近似写法（它和解码端的
    step/8 + 4*step/4 … 重构公式不互逆，实测 SNR 只有 7 dB）。
    这里直接对 8 个候选码各算一次解码结果，挑误差最小的那个——
    慢一点，但保证"编码器认为的还原值"就是解码器真正会算出来的值。
    """
    pred = 0
    index = 0
    out = bytearray()
    hi = None
    for s in samples:
        step = STEP_TABLE[index]
        base = pred
        best_code = 0
        best_pred, best_index = _adpcm_step(0, step, base, index)
        best_err = abs(s - best_pred)
        for code in range(1, 16):
            cand_pred, cand_index = _adpcm_step(code, step, base, index)
            err = abs(s - cand_pred)
            if err < best_err:
                best_err = err
                best_code = code
                best_pred, best_index = cand_pred, cand_index
        pred, index = best_pred, best_index

        if hi is None:
            hi = best_code
        else:
            out.append((hi << 4) | best_code)
            hi = None
    if hi is not None:
        out.append(hi << 4)
    return bytes(out)


def adpcm_decode(data: bytes, count: int) -> list[int]:
    """与固件 ke_voice_adpcm.h 里的解码器逐位一致（CI 用它做自检）。"""
    pred = 0
    index = 0
    out = []
    for byte in data:
        for code in (byte >> 4, byte & 0xF):
            if len(out) >= count:
                return out
            step = STEP_TABLE[index]
            diff = step >> 3
            if code & 4:
                diff += step
            if code & 2:
                diff += step >> 1
            if code & 1:
                diff += step >> 2
            pred += -diff if code & 8 else diff
            pred = max(-32768, min(32767, pred))
            index += INDEX_TABLE[code]
            index = max(0, min(88, index))
            out.append(pred)
    return out


# ---------------------------------------------------------------- 合成

def synth(text: str, voice: str, rate: str) -> bytes:
    """返回 16 kHz 单声道 s16le。同样的 (voice, text, rate) 只合成一次。"""
    CACHE.mkdir(exist_ok=True)
    key = hashlib.sha1(f"{voice}|{rate}|{text}".encode()).hexdigest()[:16]
    pcm_path = CACHE / f"{key}.pcm"
    if pcm_path.exists():
        return pcm_path.read_bytes()

    mp3 = CACHE / f"{key}.mp3"
    edge_tts = shutil.which("edge-tts") or str(pathlib.Path(sys.executable).with_name("edge-tts"))
    if not pathlib.Path(edge_tts).exists():
        sys.exit("!! 缺少 edge-tts：pip install edge-tts")
    # edge-tts 的微软接口会限流（503），重试几次顺便让并发关系软下来
    import time
    for attempt in range(1, 6):
        try:
            subprocess.run(
                [edge_tts, "--voice", voice, "--rate", rate, "--text", text,
                 "--write-media", str(mp3)],
                check=True, capture_output=True,
            )
            break
        except subprocess.CalledProcessError as exc:
            if attempt == 5:
                sys.stderr.write(exc.stderr.decode("utf-8", "replace")[-400:] + "\n")
                sys.exit(f"!! edge-tts 合成失败（重试 5 次）：{text}")
            time.sleep(3 * attempt)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(mp3),
         "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", str(pcm_path)],
        check=True,
    )
    return pcm_path.read_bytes()


def polish(raw: bytes) -> list[int]:
    """去首尾静音 → 峰值归一 → 5 ms 淡入淡出（防止喇叭"啪"一声）。"""
    samples = list(struct.unpack(f"<{len(raw) // 2}h", raw))

    # 首尾静音：低于 -50 dBFS 认为无声，各留 20 ms 余量
    thr = int(32768 * 0.003)
    head = next((i for i, s in enumerate(samples) if abs(s) > thr), 0)
    tail = next((i for i, s in enumerate(reversed(samples)) if abs(s) > thr), 0)
    pad = SAMPLE_RATE // 50
    head = max(0, head - pad)
    tail = max(0, len(samples) - tail + pad)
    samples = samples[head:tail]
    if not samples:
        return [0] * (SAMPLE_RATE // 10)

    peak = max(1, max(abs(s) for s in samples))
    gain = (TARGET_PEAK * 32767) / peak
    samples = [int(s * gain) for s in samples]

    fade = SAMPLE_RATE // 200            # 5 ms
    for i in range(min(fade, len(samples))):
        samples[i] = samples[i] * i // fade
        samples[-1 - i] = samples[-1 - i] * i // fade
    return samples


# ---------------------------------------------------------------- 输出

def emit_c(clips: list[tuple[str, bytes, int]]) -> None:
    lines: list[str] = [
        "// SPDX-License-Identifier: Apache-2.0",
        "// 自动生成，不要手改：firmware/tools/gen_voice.py",
        "//",
        "// 语音提示：16 kHz 单声道 IMA ADPCM（4 bit），解码见 ke_voice.c",
        "",
        '#include "ke_voice_ids.h"',
        '#include "ke_voice.h"',
        "",
    ]
    for i, (name, adpcm, _) in enumerate(clips):
        lines.append(f"/* {name}: {len(adpcm)} 字节 ADPCM */")
        lines.append(f"static const uint8_t s_voice_{i}[] = {{")
        for off in range(0, len(adpcm), 16):
            chunk = ", ".join(f"0x{b:02X}" for b in adpcm[off:off + 16])
            lines.append(f"\t{chunk},")
        lines.append("};")
        lines.append("")

    lines.append("const ke_voice_clip_t ke_voice_clips[KE_VOICE_COUNT] = {")
    for i, (name, adpcm, samples) in enumerate(clips):
        lines.append(f"\t[KE_VOICE_{name}] = {{ s_voice_{i}, {samples} }},")
    lines.append("};")
    lines.append("")
    (AP / "ke_voice_data.c").write_text("\n".join(lines), encoding="utf-8")

    ids: list[str] = [
        "// SPDX-License-Identifier: Apache-2.0",
        "// 自动生成，不要手改：firmware/tools/gen_voice.py",
        "",
        "#pragma once",
        "",
        "/* 语音提示 ID。加/删提示语改 gen_voice.py 的 PROMPTS 后重跑脚本。 */",
        "typedef enum {",
    ]
    for name, _, _ in clips:
        ids.append(f"\tKE_VOICE_{name},")
    ids += ["\tKE_VOICE_COUNT", "} ke_voice_id_t;", ""]
    (AP / "ke_voice_ids.h").write_text("\n".join(ids), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="生成固件语音提示素材")
    ap.add_argument("--voice", default="zh-CN-XiaoxiaoNeural", help="edge-tts 音色")
    ap.add_argument("--list", action="store_true", help="只打印清单，不写文件")
    args = ap.parse_args()

    clips: list[tuple[str, bytes, int]] = []
    total_bytes = 0
    total_s = 0.0
    print(f"{'id':18}{'文案':28}{'秒':>6}{'KB':>8}{'SNR':>8}")
    for name, text, rate in PROMPTS:
        pcm = polish(synth(text, args.voice, rate))
        adpcm = adpcm_encode(pcm)
        decoded = adpcm_decode(adpcm, len(pcm))
        err = sum((a - b) ** 2 for a, b in zip(pcm, decoded)) or 1
        sig = sum(a * a for a in pcm) or 1
        snr = 10 * math.log10(sig / err)
        total_bytes += len(adpcm)
        total_s += len(pcm) / SAMPLE_RATE
        clips.append((name, adpcm, len(pcm)))
        print(f"{name:18}{text:28}{len(pcm) / SAMPLE_RATE:6.2f}{len(adpcm) / 1024:8.1f}{snr:8.0f}")

    print(f"\n合计 {len(clips)} 句 / {total_s:.1f} s / {total_bytes / 1024:.1f} KB ADPCM")
    if args.list:
        return 0
    emit_c(clips)
    print(f"已写入 {AP / 'ke_voice_data.c'} 与 {AP / 'ke_voice_ids.h'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
