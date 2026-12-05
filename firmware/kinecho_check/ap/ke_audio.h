// SPDX-License-Identifier: Apache-2.0
/*
 * 音频：DMIC 录音（32 kHz）→ 16 kHz WAV 编码；I2S 播放 WAV；提示音。
 *
 * 关键事实来自 firmware/docs/dmic-findings.md 与 probes/6~8：
 *   1) DMIC 出数据必须把 AUD_CONFIG.bit3(adc_en) 置 1（DMIC 与 ADC 共用 CIC/抽取链）；
 *   2) 采样不是"轮询有没有数据"而是看 FIFO 状态位 DMIC_EMPTY(bit23)，非空才读一个；
 *   3) I2S 一个 16 bit 样点写成 uint32 低半字，同时写两个声道才有声音；
 *   4) I2S 用 I2S_GPIO_GROUP_1（= GPIO40/41/42/43，即原理图的 I2S1）。
 */
#pragma once

#include <stdint.h>

typedef enum {
	KE_BEEP_OK = 0,    /* 录完/发完：两声上行短音 */
	KE_BEEP_ERR,       /* 失败：低音 */
	KE_BEEP_NEW,       /* 新留言：两声轻快提示 */
	KE_BEEP_NONE,      /* 没有新消息：单短音 */
	KE_BEEP_REC,       /* 开始录音：一声短促“滴”，提示语里说的就是它 */
} ke_beep_t;

/* 打开功放关断脚、初始化 I2S(16 kHz) 与 DMIC(32 kHz) */
void ke_audio_init(void);

/* 录音：录到 KEY1 松开或写满 max_samples 为止，返回 32 kHz 样点数。
 *
 * 特殊返回 KE_REC_SETUP：录音过程中同时按住两个键 ≥ KE_SETUP_HOLD_MS，
 * 说明用户要进配网而不是说话的。调用方应丢弃这段录音。 */
int ke_audio_record(int16_t *dst, int max_samples);
#define KE_REC_SETUP  (-100)

/* 32 kHz PCM → 16 kHz 单声道 16 bit WAV（去直流 + 自适应增益）。
 * 返回写入 wav 的字节数，失败返回负数。cap 至少要为 samples*2/2 + 44。 */
int ke_audio_encode_wav(const int16_t *pcm32k, int samples, uint8_t *wav, int cap);

/* 播放一段 WAV；abort_cb 返回 true 时立刻停（KEY2 打断/按键切歌）。
 * 返回 0 = 播完，1 = 被打断，负数 = 解析/参数错误 */
int ke_audio_play_wav(const uint8_t *wav, int len, int (*abort_cb)(void));

/* 提示音（会自己开关功放） */
void ke_audio_beep(ke_beep_t kind);

/* 播放一段已经归一化的 16 kHz 单声道 PCM（语音提示用）。
 * 和播放 WAV 走同一条 I2S 通路：同样按实测硬件帧率插值重采样、同样一阶滤波，
 * 但没有峰值归一化（素材在生成时已经归一）。abort_cb 返回 true 时立刻停。 */
int ke_audio_play_pcm16(const int16_t *pcm, uint32_t frames, int (*abort_cb)(void));

/* 播放音量（0-100，立即生效）。0 = 静音，100 = 原始电平。
 * 在 I2S 输出口统一缩放，所以留言、提示音、语音播报一起变。 */
void ke_audio_set_volume(int pct);

/* 当前音量（0-100） */
int ke_audio_volume(void);

/* 想让功放省电时调（播放/提示音之外保持关闭） */
void ke_audio_amp_off(void);
