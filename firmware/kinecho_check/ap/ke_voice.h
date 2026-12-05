// SPDX-License-Identifier: Apache-2.0
/*
 * 语音提示：把编进固件的 IMA ADPCM 提示语解成 16 kHz PCM，走 I2S 播出来。
 *
 * 为什么要有它
 * ------------------------------------------------------------------
 * 这台设备没有屏幕，灯只能表达"大概在干什么"，表达不了"为什么"。
 * 用户实测第一反应是"闪黄灯到底是什么意思"——所以每个状态切换都配一句人声，
 * 联网、配网、新消息、发送结果都能听懂，不用记灯语。
 *
 * 约束
 * ------------------------------------------------------------------
 *   1. 提示语是离线 TTS 生成、I MA ADPCM 压进 flash 的（见 tools/gen_voice.py），
 *      设备不联网也能说话；
 *   2. 播放走和留言同一条 I2S 通路，可被按键打断（不会卡住录音/配网手势）；
 *   3. 只在 app_task 里调用，不引入新的并发。
 */
#pragma once

#include <stdint.h>
#include <stdbool.h>

#include "ke_voice_ids.h"

/* 一句提示语：ADPCM 字节流 + 样点数（每字节两个 4 bit 样点） */
typedef struct {
	const uint8_t *adpcm;
	uint32_t       samples;
} ke_voice_clip_t;

extern const ke_voice_clip_t ke_voice_clips[KE_VOICE_COUNT];

/* 分配解码缓冲（PSRAM）。返回 false 表示内存不够，语音提示会静默跳过。 */
bool ke_voice_init(void);

/* 播一句提示语，阻塞到播完或 abort_cb 返回 1（按键打断）。
 * 返回 1 表示被打断，0 表示播完，负数表示没播（没初始化/没有这段素材）。 */
int ke_voice_say(ke_voice_id_t id, int (*abort_cb)(void));
