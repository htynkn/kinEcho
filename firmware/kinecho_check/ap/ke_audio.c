// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <driver/gpio.h>
#include <driver/i2s.h>
#include <driver/aud_dmic.h>

#include "kinecho_config.h"
#include "ke_keys.h"
#include "ke_audio.h"

#define TAG "KE-AUD"

bk_err_t gpio_dev_unmap(gpio_id_t gpio_id);

/* AUD 寄存器直读：DMIC 走这条最省事（SDK 没有给阻塞式取样的 API） */
#define AUD_REG(o)     (*(volatile uint32_t *)(0x47800000u + (o)))
#define A_CONFIG       0xC0u   /* AUD_CONFIG：bit3 adc_en（共享 CIC 引擎） */
#define A_FIFO_ST      0x38u   /* FIFO 状态：bit23 = DMIC 空 */
#define A_DMIC_PORT    0x4Cu   /* DMIC 数据口：低 16 位 = L 通道 */
#define DMIC_EMPTY     (1u << 23)

/* ---------------------------------------------------------------- 功放 */

static void amp_on(void)
{
	bk_gpio_set_output_high(KE_PIN_AMP_CTRL);
	/* NS4168 上电有几十 ms 稳定期，等它避免"噗"声 */
	rtos_delay_milliseconds(30);
}

void ke_audio_amp_off(void)
{
	bk_gpio_set_output_low(KE_PIN_AMP_CTRL);
}

/* ---------------------------------------------------------------- I2S */

static inline void i2s_put(int16_t s);

/* 实测的硬件播放帧率（帧/秒）。
 * 本板 I2S 实际速率是配置值的 2 倍（配 16 kHz 跑成约 32 kHz），直接喂 16 kHz
 * 数据就是 2 倍速 + 失真。这里不猜也不写死：开机用静音实测一次，
 * 之后所有放音都按实测帧率做插值重采样。 */
static uint32_t s_hw_rate = KE_AUDIO_RATE;

/* 音量（Q8）：256 = 100%。放在 i2s_put 里统一缩放，
 * 留言/提示音/语音播报走同一条出口，不需要各自算增益。 */
static volatile int32_t s_vol_q8 = 256;

void ke_audio_set_volume(int pct)
{
	if (pct < 0) {
		pct = 0;
	}
	if (pct > 100) {
		pct = 100;
	}
	s_vol_q8 = (int32_t)(pct * 256 / 100);
	KE_LOG("音量 -> %d%%\r\n", pct);
}

int ke_audio_volume(void)
{
	return (int)(s_vol_q8 * 100 / 256);
}

static void calibrate_playback_rate(void)
{
	const int N = KE_AUDIO_RATE;        /* 16000 帧，硬件若真是 16k 就该用 1000 ms */
	uint32_t t0 = rtos_get_time();
	for (int i = 0; i < N; i++) {
		i2s_put(0);                     /* 功放关着，听不见 */
	}
	uint32_t ms = rtos_get_time() - t0;
	if (ms < 50) {
		ms = 50;                        /* 异常保护 */
	}
	uint32_t hw_rate = (uint32_t)(((uint64_t)N * 1000u) / ms);
	if (hw_rate < 4000) {
		hw_rate = 4000;
	}
	if (hw_rate > 96000) {
		hw_rate = 96000;
	}
	s_hw_rate = hw_rate;
	KE_LOG("播放校准：16000 帧静音推送 %u ms → 硬件约 %u 帧/s\r\n",
	       (unsigned)ms, (unsigned)hw_rate);
}

static inline void i2s_put(int16_t s)
{
	/* 音量在最后一个环节统一缩放：0 不受影响（静音/校准走这里） */
	s = (int16_t)(((int32_t)s * s_vol_q8) >> 8);
	/* 实测：16 bit 样点写低半字、左右声道各写一次才有声音（probes/7、8） */
	uint32_t d = (uint32_t)(uint16_t)s;
	uint32_t ready = 0, guard = 0;
	do {
		bk_i2s_get_write_ready(&ready);
	} while (!ready && ++guard < 200000);
	bk_i2s_write_data(I2S_CHANNEL_1, &d, 1);
	bk_i2s_write_data(I2S_CHANNEL_2, &d, 1);
}

static int i2s_open(void)
{
	bk_i2s_driver_init();
	i2s_config_t cfg = DEFAULT_I2S_CONFIG();
	cfg.samp_rate = I2S_SAMP_RATE_16000;
	bk_err_t ret = bk_i2s_init(I2S_GPIO_GROUP_1, &cfg);
	if (ret == BK_OK) {
		bk_i2s_set_role(I2S_ROLE_MASTER);
		bk_i2s_enable(I2S_ENABLE);
	}
	return ret;
}

/* ---------------------------------------------------------------- 初始化 */

void ke_audio_init(void)
{
	gpio_dev_unmap(KE_PIN_AMP_CTRL);
	bk_gpio_disable_input(KE_PIN_AMP_CTRL);
	bk_gpio_enable_output(KE_PIN_AMP_CTRL);
	bk_gpio_set_output_low(KE_PIN_AMP_CTRL);   /* 默认关功放 */

	KE_LOG("i2s init = %d\r\n", i2s_open());

	aud_dmic_config_t dcfg = DEFAULT_AUD_DMIC_CONFIG();
	dcfg.samp_rate = KE_MIC_RATE;
	dcfg.dmic_chl  = AUD_DMIC_CHL_LR;
	dcfg.clk_src   = AUD_CLK_APLL;

	bk_err_t r1 = bk_aud_dmic_init(&dcfg);
	bk_err_t r2 = bk_aud_dmic_start();
	/* DMIC 与 ADC 共用 CIC/抽取链，这一位置 1 才会出样点（见 dmic-findings.md） */
	AUD_REG(A_CONFIG) |= (1u << 3);
	rtos_delay_milliseconds(50);
	KE_LOG("dmic init=%d start=%d cfg=0x%08x\r\n", r1, r2, AUD_REG(A_CONFIG));

	calibrate_playback_rate();
}

/* ---------------------------------------------------------------- 录音 */

int ke_audio_record(int16_t *dst, int max_samples)
{
	int n = 0;
	uint32_t spin = 0;

	/* 先倒掉按下之前积压在 FIFO 里的旧样点（不倒的话开头会带一点"上个世纪"的声音） */
	for (int i = 0; i < 4096 && !(AUD_REG(A_FIFO_ST) & DMIC_EMPTY); i++) {
		(void)AUD_REG(A_DMIC_PORT);
	}

	/* 双键同时按住 = 要进配网的信号。在录音循环里检测是必需的，
	 * 因为按 KEY1 会立刻开始录音并把主循环卡在这里最多 20 秒。 */
	uint32_t both_since = 0;
	int both_div = 0;

	while (n < max_samples) {
		/* 每个样点都看一眼按键，松手立刻停（32 kHz → 31 µs 一次） */
		if (!ke_key_raw_down(KE_KEY_1)) {
			break;
		}
		if (ke_key_raw_down(KE_KEY_2)) {
			/* 不用每个样点都读时钟：512 样点（≈16 ms）查一次足够 */
			if (both_since == 0) {
				both_since = rtos_get_time();
				both_div = 0;
			} else if (++both_div >= 512) {
				both_div = 0;
				if (rtos_get_time() - both_since >= KE_SETUP_HOLD_MS) {
					KE_LOG("双键按住 %d ms，转配网模式\r\n", KE_SETUP_HOLD_MS);
					return KE_REC_SETUP;
				}
			}
		} else {
			both_since = 0;
			both_div = 0;
		}
		if (!(AUD_REG(A_FIFO_ST) & DMIC_EMPTY)) {
			dst[n++] = (int16_t)(AUD_REG(A_DMIC_PORT) & 0xFFFF);
			spin = 0;
		} else if (++spin > 400000u) {
			KE_LOG("录音等 FIFO 超时，n=%d\r\n", n);
			break;
		}
	}
	return n;
}

/* ---------------------------------------------------------------- 编码 */

static void put_le16(uint8_t *p, uint16_t v)
{
	p[0] = (uint8_t)v;
	p[1] = (uint8_t)(v >> 8);
}

static void put_le32(uint8_t *p, uint32_t v)
{
	p[0] = (uint8_t)v;
	p[1] = (uint8_t)(v >> 8);
	p[2] = (uint8_t)(v >> 16);
	p[3] = (uint8_t)(v >> 24);
}

static uint32_t get_le32(const uint8_t *p)
{
	return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint16_t get_le16(const uint8_t *p)
{
	return (uint16_t)(p[0] | (p[1] << 8));
}

int ke_audio_encode_wav(const int16_t *pcm32k, int samples, uint8_t *wav, int cap)
{
	const int dec = KE_MIC_DECIMATE;
	int frames = samples / dec;
	if (frames < 16 || cap < 44 + frames * 2) {
		return -1;
	}

	/* 32k → 16k：两样点取平均（顺便当低通），同时求直流分量 */
	int32_t sum = 0;
	int16_t *out = (int16_t *)(wav + 44);
	for (int i = 0; i < frames; i++) {
		int32_t v = ((int32_t)pcm32k[i * dec] + pcm32k[i * dec + 1]) / 2;
		out[i] = (int16_t)v;
		sum += v;
	}
	int32_t mean = sum / frames;

	/* 去直流 + 自适应增益到 70% 满量程，兼顾小声说话和大喊 */
	int32_t peak = 1;
	for (int i = 0; i < frames; i++) {
		int32_t v = (int32_t)out[i] - mean;
		if (v > peak) peak = v;
		if (-v > peak) peak = -v;
	}
	int32_t gain_q8 = (23170 << 8) / peak;        /* 23170 ≈ 32767 * 0.707 */
	if (gain_q8 > (8 << 8)) gain_q8 = 8 << 8;     /* 最多放大 8 倍，别把底噪抬满 */
	if (gain_q8 < (1 << 8)) gain_q8 = 1 << 8;     /* 太响的只减不增 */
	for (int i = 0; i < frames; i++) {
		int32_t v = (((int32_t)out[i] - mean) * gain_q8) >> 8;
		if (v > 32767) v = 32767;
		if (v < -32768) v = -32768;
		out[i] = (int16_t)v;
	}

	int data_bytes = frames * 2;
	os_memcpy(wav, "RIFF", 4);
	put_le32(wav + 4, 36 + data_bytes);
	os_memcpy(wav + 8, "WAVEfmt ", 8);
	put_le32(wav + 16, 16);
	put_le16(wav + 20, 1);                 /* PCM */
	put_le16(wav + 22, 1);                 /* 单声道 */
	put_le32(wav + 24, KE_AUDIO_RATE);
	put_le32(wav + 28, KE_AUDIO_RATE * 2); /* byte rate */
	put_le16(wav + 32, 2);                 /* block align */
	put_le16(wav + 34, 16);                /* bits */
	os_memcpy(wav + 36, "data", 4);
	put_le32(wav + 40, data_bytes);

	return 44 + data_bytes;
}

/* ---------------------------------------------------------------- 播放 */

typedef struct {
	uint32_t rate;
	uint16_t channels;
	uint16_t bits;
	const uint8_t *data;
	uint32_t frames;
} wav_info_t;

static int parse_wav(const uint8_t *wav, int len, wav_info_t *out)
{
	if (len < 44 || os_memcmp(wav, "RIFF", 4) || os_memcmp(wav + 8, "WAVE", 4)) {
		return -1;
	}
	int pos = 12;
	int have_fmt = 0;
	out->data = NULL;
	while (pos + 8 <= len) {
		const uint8_t *id = wav + pos;
		uint32_t size = get_le32(wav + pos + 4);
		int body = pos + 8;
		if (!os_memcmp(id, "fmt ", 4) && body + 16 <= len) {
			out->channels = get_le16(wav + body + 2);
			out->rate = get_le32(wav + body + 4);
			out->bits = get_le16(wav + body + 14);
			have_fmt = 1;
		} else if (!os_memcmp(id, "data", 4)) {
			if (size == 0 || size > (uint32_t)(len - body)) {
				size = (uint32_t)(len - body);
			}
			out->data = wav + body;
			uint32_t block = (uint32_t)out->channels * (out->bits / 8);
			out->frames = block ? size / block : 0;
			break;
		}
		pos = body + size + (size & 1);
	}
	if (!have_fmt || !out->data || out->frames == 0) {
		return -2;
	}
	if (out->bits != 16 || out->channels < 1 || out->channels > 2) {
		return -3;
	}
	if (out->rate != KE_AUDIO_RATE) {
		/* 服务端只存 16 kHz，真遇到别的就按 16 kHz 播（会变调但不会哑） */
		KE_LOG("警告：WAV 采样率 %u != %d，按 %d 播放\r\n", out->rate, KE_AUDIO_RATE, KE_AUDIO_RATE);
	}
	return 0;
}

/* 一阶滤波：去直流/低频隆隆声（~100 Hz）+ 压一点高频嘶声（~5 kHz）。
 * 系数按 16 kHz 输入算：1-exp(-2*pi*fc/fs)，Q15 定点。 */
#define KE_HP_Q15   1262
#define KE_LP_Q15   28164

typedef struct {
	int32_t hp_lp;
	int32_t lp_lp;
} ke_filter_t;

static inline int32_t filt_apply(ke_filter_t *f, int32_t x)
{
	f->hp_lp += ((x - f->hp_lp) * KE_HP_Q15) >> 15;
	int32_t hp = x - f->hp_lp;
	f->lp_lp += ((hp - f->lp_lp) * KE_LP_Q15) >> 15;
	return f->lp_lp;
}

int ke_audio_play_wav(const uint8_t *wav, int len, int (*abort_cb)(void))
{
	wav_info_t info = {0};
	if (parse_wav(wav, len, &info) != 0) {
		return -1;
	}

#define KE_SAMPLES  ((int32_t)(int16_t)get_le16(info.data + i * info.channels * 2))

	/* 峰值 → 归一到 0.75 满量程（留 25% 余量，避免功放/喇叭削顶失真），最多放大 3 倍 */
	int32_t peak = 1;
	for (uint32_t i = 0; i < info.frames; i++) {
		int32_t v = KE_SAMPLES;
		if (v > peak) peak = v;
		if (-v > peak) peak = -v;
	}
	int32_t gain_q8 = (24576 << 8) / peak;
	if (gain_q8 > (3 << 8)) gain_q8 = 3 << 8;
	if (gain_q8 < (1 << 8)) gain_q8 = 1 << 8;

	/* 输入样点位置步进（Q16）：每个输出样点前进多少输入样点 */
	uint32_t in_rate = info.rate ? info.rate : KE_AUDIO_RATE;
	uint32_t step = (uint32_t)(((uint64_t)in_rate << 16) / s_hw_rate);
	if (step == 0) {
		step = 1;
	}

	if (info.frames < 2) {
		return -1;
	}

	ke_filter_t f = {0};
	f.hp_lp = (int32_t)(int16_t)get_le16(info.data);   /* 以第一个样点做初值，避免起播爆音 */
	uint32_t pos = 0;
	uint32_t cur = 0;
	int32_t fy_cur = 0, fy_nxt = 0;

	/* 先算 0、1 两个样点的滤波值 */
	{
		uint32_t i = 0;
		fy_cur = filt_apply(&f, KE_SAMPLES);
		i = 1;
		fy_nxt = filt_apply(&f, KE_SAMPLES);
	}

	amp_on();
	uint32_t t0 = rtos_get_time();
	uint32_t out = 0;
	for (;;) {
		uint32_t k = pos >> 16;
		if (k + 1 >= info.frames) {
			break;
		}
		while (cur < k) {                     /* 滤波值前进到 k */
			fy_cur = fy_nxt;
			cur++;
			uint32_t i = (cur + 1 < info.frames) ? (cur + 1) : cur;
			fy_nxt = filt_apply(&f, KE_SAMPLES);
		}
		int32_t frac = (int32_t)(pos & 0xFFFF);
		int32_t a = (fy_cur * gain_q8) >> 8;
		int32_t b = (fy_nxt * gain_q8) >> 8;
		int32_t v = a + (((b - a) * frac) >> 16);   /* 线性插值 */
		if (v > 32767) v = 32767;
		if (v < -32768) v = -32768;
		i2s_put((int16_t)v);

		if ((out & 0x7F) == 0 && abort_cb && abort_cb()) {
			ke_audio_amp_off();
			return 1;
		}
		out++;
		pos += step;
	}
#undef KE_SAMPLES

	uint32_t elapsed = rtos_get_time() - t0;
	uint32_t expect = (uint32_t)((uint64_t)info.frames * 1000u / in_rate);
	KE_LOG("播放：%u 帧/%.2fs → 输出 %u 帧，推送 %u ms（应为 %u ms）\r\n",
	       (unsigned)info.frames, (double)info.frames / in_rate,
	       (unsigned)out, (unsigned)elapsed, (unsigned)expect);

	/* 别让最后一个样点被功放关断切掉 */
	rtos_delay_milliseconds(30);
	ke_audio_amp_off();
	return 0;
}

int ke_audio_play_pcm16(const int16_t *pcm, uint32_t frames, int (*abort_cb)(void))
{
	if (!pcm || frames < 2) {
		return -1;
	}

	/* 与 play_wav 同一套重采样/滤波，只是不扫峰值、不加增益：
	 * 语音素材在生成时已经归一化到 0.85 满量程。 */
	uint32_t step = (uint32_t)(((uint64_t)KE_AUDIO_RATE << 16) / s_hw_rate);
	if (step == 0) {
		step = 1;
	}

	ke_filter_t f = {0};
	f.hp_lp = pcm[0];
	f.lp_lp = 0;
	int32_t fy_cur = filt_apply(&f, pcm[0]);
	int32_t fy_nxt = filt_apply(&f, pcm[1]);
	uint32_t cur = 0;
	uint32_t pos = 0;

	amp_on();
	uint32_t t0 = rtos_get_time();
	uint32_t out = 0;
	for (;;) {
		uint32_t k = pos >> 16;
		if (k + 1 >= frames) {
			break;
		}
		while (cur < k) {
			fy_cur = fy_nxt;
			cur++;
			uint32_t i = (cur + 1 < frames) ? (cur + 1) : cur;
			fy_nxt = filt_apply(&f, pcm[i]);
		}
		int32_t frac = (int32_t)(pos & 0xFFFF);
		int32_t v = fy_cur + (((fy_nxt - fy_cur) * frac) >> 16);
		if (v > 32767) v = 32767;
		if (v < -32768) v = -32768;
		i2s_put((int16_t)v);

		if ((out & 0x7F) == 0 && abort_cb && abort_cb()) {
			ke_audio_amp_off();
			return 1;
		}
		out++;
		pos += step;
	}

	KE_LOG("语音播放：%u 帧 → 输出 %u 帧，%u ms\r\n",
	       (unsigned)frames, (unsigned)out, (unsigned)(rtos_get_time() - t0));

	rtos_delay_milliseconds(20);
	ke_audio_amp_off();
	return 0;
}

/* ---------------------------------------------------------------- 提示音 */
static const int16_t s_sin64[64] = {
	0, 3212, 6393, 9512, 12539, 15446, 18204, 20787,
	23170, 25329, 27245, 28898, 30273, 31356, 32137, 32609,
	32767, 32609, 32137, 31356, 30273, 28898, 27245, 25329,
	23170, 20787, 18204, 15446, 12539, 9512, 6393, 3212,
	0, -3212, -6393, -9512, -12539, -15446, -18204, -20787,
	-23170, -25329, -27245, -28898, -30273, -31356, -32137, -32609,
	-32767, -32609, -32137, -31356, -30273, -28898, -27245, -25329,
	-23170, -20787, -18204, -15446, -12539, -9512, -6393, -3212,
};

static void tone(uint32_t freq, uint32_t ms, int32_t amp)
{
	uint32_t t0 = rtos_get_time();
	uint32_t phase = 0;
	uint32_t inc = (uint32_t)(((uint64_t)freq << 16) / s_hw_rate);  /* Q16 相位步进 */
	uint32_t total = (uint32_t)(((uint64_t)s_hw_rate * ms) / 1000u);
	uint32_t fade = s_hw_rate / 200;               /* 5 ms 淡入淡出，避免爆音 */

	for (uint32_t i = 0; i < total; i++) {
		phase += inc;
		int32_t v = s_sin64[(phase >> 16) & 63];
		v = (v * amp) >> 15;
		if (i < fade) {
			v = (v * (int32_t)i) / (int32_t)fade;
		} else if (i + fade > total) {
			v = (v * (int32_t)(total - i)) / (int32_t)fade;
		}
		i2s_put((int16_t)v);
	}
	KE_LOG("提示音 %u Hz / %u ms：推送耗时 %u ms\r\n",
	       (unsigned)freq, (unsigned)ms, (unsigned)(rtos_get_time() - t0));
}

static void silence(uint32_t ms)
{
	uint32_t total = (uint32_t)(((uint64_t)s_hw_rate * ms) / 1000u);
	for (uint32_t i = 0; i < total; i++) {
		i2s_put(0);
	}
}

void ke_audio_beep(ke_beep_t kind)
{
	amp_on();
	switch (kind) {
	case KE_BEEP_OK:
		tone(880, 60, 7000);
		silence(40);
		tone(1320, 80, 8000);
		break;
	case KE_BEEP_ERR:
		tone(300, 220, 9000);
		silence(60);
		tone(220, 220, 9000);
		break;
	case KE_BEEP_NEW:
		tone(660, 90, 8000);
		silence(40);
		tone(990, 110, 8000);
		break;
	case KE_BEEP_NONE:
	default:
		tone(440, 90, 6000);
		break;
	case KE_BEEP_REC:
		tone(1200, 70, 7000);
		break;
	}
	rtos_delay_milliseconds(20);
	ke_audio_amp_off();
}
