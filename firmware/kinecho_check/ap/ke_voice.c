// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>

#include "kinecho_config.h"
#include "ke_audio.h"
#include "ke_voice.h"

#define TAG "KE-VOICE"

/* IMA ADPCM 步长表（与 tools/gen_voice.py 里的 STEP_TABLE 必须完全一致） */
static const int16_t s_step[89] = {
	7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31,
	34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143,
	157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658,
	724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024,
	3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
	15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
};

static const int8_t s_index_delta[16] = {
	-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8,
};

static int16_t *s_pcm;          /* PSRAM：解码后的 16 kHz PCM */
static int s_pcm_cap;           /* 能放多少样点（取最长的一句） */

bool ke_voice_init(void)
{
	if (s_pcm) {
		return true;
	}
	int cap = 0;
	for (int i = 0; i < KE_VOICE_COUNT; i++) {
		if ((int)ke_voice_clips[i].samples > cap) {
			cap = (int)ke_voice_clips[i].samples;
		}
	}
	if (cap <= 0) {
		return false;
	}
	/* 多留 5%，解码长度按素材样例数算，超了就当截断 */
	s_pcm = psram_malloc((size_t)(cap + cap / 20) * sizeof(int16_t));
	if (!s_pcm) {
		KE_LOG("PSRAM 不够，语音提示不可用\r\n");
		return false;
	}
	s_pcm_cap = cap + cap / 20;
	KE_LOG("语音提示就绪：%d 句，解码缓冲 %d KB\r\n",
	       KE_VOICE_COUNT, (int)(s_pcm_cap * 2 / 1024));
	return true;
}

/* 连续流 4 bit IMA ADPCM → 16 bit PCM。和 gen_voice.py 的 adpcm_decode 一一对应：
 * 每字节高 4 bit 是先来的样点，低 4 bit 是后一个。 */
static int decode(const ke_voice_clip_t *clip, int16_t *dst, int cap)
{
	int32_t pred = 0;
	int index = 0;
	uint32_t n = 0;
	const uint8_t *p = clip->adpcm;

	while (n < clip->samples && (int)n < cap) {
		uint8_t byte = *p++;
		for (int half = 0; half < 2 && n < clip->samples && (int)n < cap; half++) {
			uint8_t code = half ? (byte & 0x0F) : (byte >> 4);
			int32_t step = s_step[index];

			int32_t diff = step >> 3;
			if (code & 4) diff += step;
			if (code & 2) diff += step >> 1;
			if (code & 1) diff += step >> 2;

			pred += (code & 8) ? -diff : diff;
			if (pred > 32767) pred = 32767;
			if (pred < -32768) pred = -32768;

			index += s_index_delta[code];
			if (index < 0) index = 0;
			if (index > 88) index = 88;

			dst[n++] = (int16_t)pred;
		}
	}
	return (int)n;
}

int ke_voice_say(ke_voice_id_t id, int (*abort_cb)(void))
{
	if (id < 0 || id >= KE_VOICE_COUNT) {
		return -1;
	}
	if (!ke_voice_init()) {
		return -2;
	}

	const ke_voice_clip_t *clip = &ke_voice_clips[id];
	int frames = decode(clip, s_pcm, s_pcm_cap);
	if (frames <= 0) {
		return -3;
	}

	KE_LOG("语音 #%d：%d 帧（%.2f s）\r\n",
	       (int)id, frames, (double)frames / KE_AUDIO_RATE);
	return ke_audio_play_pcm16(s_pcm, (uint32_t)frames, abort_cb);
}
