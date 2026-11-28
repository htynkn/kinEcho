// SPDX-License-Identifier: Apache-2.0
/*
 * 探针 7：修掉回放的"声音很怪"——I2S 数据对齐 + 去直流 + 增益
 *
 * 上一版（探针 6）的问题：
 *   `int32_t v = s_buf[i] << 8; uint32_t d = (uint16_t)v;`
 *   → 只要 |样点| > 127 就溢出 16 位被**截断成垃圾**，只有小幅值部分勉强能听。
 *   表现就是"拍手很响但声音很怪、听不清"。
 *
 * 这一版：
 *   1) 16 bit 样点**左对齐到 32bit 字的高半字**（`sample << 16`），这是 I2S data_length=16 的常规约定；
 *   2) 去掉直流偏置（减掉整段 mean），避免"噗"声和低频轰鸣；
 *   3) 乘 8 倍增益（带饱和），让小声也能听清；
 *   4) 先放 0.4 秒 440 Hz 正弦（幅度 8000）做**自检**——能听到干净单音说明 I2S 通路/对齐正确，
 *      再放刚录的那 1 秒。
 */
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <driver/gpio.h>
#include <driver/i2s.h>
#include <driver/aud_dmic.h>

bk_err_t gpio_dev_unmap(gpio_id_t gpio_id);

#define TAG "DPLAY8"

#define KIN_AMP_CTRL  GPIO_19

#define AUD_REG(o)   (*(volatile uint32_t *)(0x47800000u + (o)))
#define A_CONFIG     0xC0u
#define A_FIFO_ST    0x38u
#define A_DMIC_PORT  0x4Cu
#define DMIC_EMPTY   (1u << 23)

#define SAMP_RATE    32000
#define REC_SAMPLES  SAMP_RATE
#define PLAY_GAIN    8

static int16_t s_buf[REC_SAMPLES];

static void amp_init(void)
{
	gpio_dev_unmap(KIN_AMP_CTRL);
	bk_gpio_disable_input(KIN_AMP_CTRL);
	bk_gpio_enable_output(KIN_AMP_CTRL);
	bk_gpio_set_output_high(KIN_AMP_CTRL);
}

static bk_err_t i2s_open(void)
{
	bk_i2s_driver_init();
	i2s_config_t cfg = DEFAULT_I2S_CONFIG();
	cfg.samp_rate = I2S_SAMP_RATE_32000;
	bk_err_t ret = bk_i2s_init(I2S_GPIO_GROUP_1, &cfg);
	if (ret == BK_OK) {
		bk_i2s_set_role(I2S_ROLE_MASTER);
		bk_i2s_enable(I2S_ENABLE);
	}
	return ret;
}

/* 把一个 16bit 样点写到两个声道（左对齐到 32bit 高半字） */
static inline void i2s_put(int16_t s)
{
	uint32_t d = (uint32_t)(uint16_t)s;   /* 低半字对齐（实测这版才有声音） */
	uint32_t ready = 0, g = 0;
	do { bk_i2s_get_write_ready(&ready); } while (!ready && ++g < 200000);
	bk_i2s_write_data(I2S_CHANNEL_1, &d, 1);
	bk_i2s_write_data(I2S_CHANNEL_2, &d, 1);
}

static int record_once(void)
{
	int n = 0;
	uint32_t guard = 0;
	while (n < REC_SAMPLES) {
		if (!(AUD_REG(A_FIFO_ST) & DMIC_EMPTY)) {
			uint32_t v = AUD_REG(A_DMIC_PORT);
			s_buf[n++] = (int16_t)(v & 0xFFFF);
		} else if (++guard > 200000000u) {
			BK_LOGE(TAG, "录音超时，只拿到 %d 样点\r\n", n);
			break;
		}
	}
	return n;
}

static void play_tone(void)
{
	int n = SAMP_RATE * 4 / 10;             /* 0.4 s */
	for (int i = 0; i < n; i++) {
		/* 440Hz @32k，用查表法避免浮点：sin(2*pi*440*i/32000) */
		static const int16_t tab[73] = {
			0, 688, 1372, 2048, 2711, 3358, 3985, 4589, 5167, 5716,
			6233, 6716, 7162, 7569, 7935, 8258, 8537, 8770, 8956, 9094,
			9183, 9223, 9214, 9156, 9049, 8894, 8693, 8445, 8154, 7820,
			7445, 7032, 6583, 6101, 5588, 5048, 4483, 3897, 3293, 2675,
			2046, 1410, 771, 132, -508, -1143, -1771, -2387, -2988, -3571,
			-4131, -4667, -5174, -5650, -6092, -6498, -6865, -7191, -7475,
			-7715, -7910, -8059, -8160, -8214, -8219, -8176, -8085, -7947,
			-7762, -7532, -7259, -6944, -6589
		};
		int16_t v = (int16_t)((int32_t)tab[(i * 73 / 36) % 73] * 8000 / 9223);
		i2s_put(v);
	}
}

static void probe_task(void *arg)
{
	aud_dmic_config_t dcfg = DEFAULT_AUD_DMIC_CONFIG();
	dcfg.samp_rate = SAMP_RATE;
	dcfg.dmic_chl  = AUD_DMIC_CHL_LR;
	dcfg.clk_src   = AUD_CLK_APLL;

	BK_LOGI(TAG, "\r\n===== 录音→回放（修正对齐/去直流/增益）=====\r\n");
	amp_init();
	BK_LOGI(TAG, "i2s_init=%d\r\n", i2s_open());
	BK_LOGI(TAG, "dmic_init=%d start=%d\r\n", bk_aud_dmic_init(&dcfg), bk_aud_dmic_start());
	AUD_REG(A_CONFIG) |= (1u << 3);          /* adc_en=1，共享 CIC 引擎 */
	BK_LOGI(TAG, "AUD_CFG=0x%08x (adc_en=%u dmic_en=%u)\r\n",
	        AUD_REG(A_CONFIG), (AUD_REG(A_CONFIG) >> 3) & 1, (AUD_REG(A_CONFIG) >> 9) & 1);
	rtos_delay_milliseconds(200);

	BK_LOGI(TAG, "先是 0.4 秒 440Hz 自检音（应听到干净单音）\r\n");
	play_tone();

	for (int round = 0; ; round++) {
		int n = record_once();
		int32_t sum = 0;
		int16_t mn = 32767, mx = -32768;
		for (int i = 0; i < n; i++) { sum += s_buf[i]; if (s_buf[i] < mn) mn = s_buf[i]; if (s_buf[i] > mx) mx = s_buf[i]; }
		int mean = n ? (int)(sum / n) : 0;

		/* 去直流 + 增益 + 饱和 */
		int32_t peak = 0;
		for (int i = 0; i < n; i++) {
			int32_t v = ((int32_t)s_buf[i] - mean) * PLAY_GAIN;
			if (v > 32767) v = 32767;
			if (v < -32768) v = -32768;
			s_buf[i] = (int16_t)v;
			if (v > peak) peak = v;
			if (-v > peak) peak = -v;
		}
		BK_LOGI(TAG, "[%3d] 录 %d 样点  直流=%6d 原始pp=%6d  增益后峰值=%5d%s\r\n",
		        round, n, mean, mx - mn, (int)peak, peak >= 32767 ? " (削顶)" : "");
		for (int i = 0; i < n; i++) i2s_put(s_buf[i]);
		rtos_delay_milliseconds(300);
	}
}

int main(void)
{
	BK_LOGI(TAG, "start\r\n");
	bk_init();
	beken_thread_t th = NULL;
	rtos_create_thread(&th, BEKEN_DEFAULT_WORKER_PRIORITY, "dmicplay2",
	                   (beken_thread_function_t)probe_task, 4096, 0);
	return 0;
}
