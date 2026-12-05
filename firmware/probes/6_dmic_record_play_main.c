// SPDX-License-Identifier: Apache-2.0
/*
 * 探针 6：DMIC 录音 → 喇叭回放（人耳判定灵敏度的终极测试）
 *
 * 背景：2026-11-28 已确认 DMIC 通路可用，关键是 `AUD_CONFIG.bit3 (adc_en)` 必须为 1
 *       （DMIC 与 ADC 共用 CIC/抽取链）。L/R 也已确认接对（U7=3.3V / U5=0V）。
 *
 * 本探针循环执行：录 1 秒（32 kHz，取 L 通道）→ 通过 I2S 喇叭放出来 → 打印该段统计。
 * 人耳一听就知道麦克风是否可用、灵敏度大概什么水平。
 *
 * 采样方式：不轮询"有没有数据"（那样会读出一堆 0），而是看 FIFO 状态位的 DMIC_EMPTY(bit23)，
 *          非空才读一个样点 —— FIFO 每次读走一个条目，天然按 32 kHz 节拍。
 */
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <driver/gpio.h>
#include <driver/i2s.h>
#include <driver/aud_dmic.h>

bk_err_t gpio_dev_unmap(gpio_id_t gpio_id);

#define TAG "DMICPLAY"

#define KIN_AMP_CTRL  GPIO_19

#define AUD_REG(o)   (*(volatile uint32_t *)(0x47800000u + (o)))
#define A_CONFIG     0xC0u
#define A_FIFO_ST    0x38u
#define A_DMIC_PORT  0x4Cu
#define DMIC_EMPTY   (1u << 23)

#define SAMP_RATE    32000
#define REC_SAMPLES  SAMP_RATE          /* 录 1 秒 */
static int16_t s_buf[REC_SAMPLES];

static void amp_init(void)
{
	gpio_dev_unmap(KIN_AMP_CTRL);
	bk_gpio_disable_input(KIN_AMP_CTRL);
	bk_gpio_enable_output(KIN_AMP_CTRL);
	bk_gpio_set_output_high(KIN_AMP_CTRL);      /* NS4168 SHUTDOWN 拉高 = 开 */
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

/* 录 1 秒：FIFO 非空才读，取 L 通道（低 16 位） */
static int record_once(void)
{
	int n = 0;
	uint32_t guard = 0;
	while (n < REC_SAMPLES) {
		if (!(AUD_REG(A_FIFO_ST) & DMIC_EMPTY)) {
			uint32_t v = AUD_REG(A_DMIC_PORT);
			s_buf[n++] = (int16_t)(v & 0xFFFF);
		} else {
			if (++guard > 200000000u) {      /* 超时保护 */
				BK_LOGE(TAG, "录音超时，只拿到 %d 个样点\r\n", n);
				break;
			}
		}
	}
	return n;
}

static void play_once(int n)
{
	for (int i = 0; i < n; i++) {
		uint32_t ready = 0, g = 0;
		do { bk_i2s_get_write_ready(&ready); } while (!ready && ++g < 100000);
		int32_t v = s_buf[i] << 8;               /* 16bit -> I2S 数据位宽，先放大一点 */
		uint32_t d = ((uint32_t)(uint16_t)v) | 0; /* 单声道填到两个通道 */
		bk_i2s_write_data(I2S_CHANNEL_1, &d, 1);
		bk_i2s_write_data(I2S_CHANNEL_2, &d, 1);
	}
}

static void probe_task(void *arg)
{
	aud_dmic_config_t dcfg = DEFAULT_AUD_DMIC_CONFIG();
	dcfg.samp_rate = SAMP_RATE;
	dcfg.dmic_chl  = AUD_DMIC_CHL_LR;
	dcfg.clk_src   = AUD_CLK_APLL;

	BK_LOGI(TAG, "\r\n===== 录音→回放 闭环测试 =====\r\n");
	amp_init();
	BK_LOGI(TAG, "i2s_init = %d\r\n", i2s_open());

	BK_LOGI(TAG, "dmic_init = %d, start = %d\r\n",
	        bk_aud_dmic_init(&dcfg), bk_aud_dmic_start());
	/* 关键补丁：让共用的 CIC/ADC 引擎跑起来，否则 DMIC 不出数据 */
	AUD_REG(A_CONFIG) |= (1u << 3);
	BK_LOGI(TAG, "AUD_CFG=0x%08x (adc_en=%u dmic_en=%u)\r\n",
	        AUD_REG(A_CONFIG), (AUD_REG(A_CONFIG) >> 3) & 1, (AUD_REG(A_CONFIG) >> 9) & 1);
	rtos_delay_milliseconds(200);          /* 丢掉上电瞬态 */

	for (int round = 0; ; round++) {
		int n = record_once();
		int16_t mn = 32767, mx = -32768;
		int64_t sum = 0, sum2 = 0;
		for (int i = 0; i < n; i++) {
			if (s_buf[i] < mn) mn = s_buf[i];
			if (s_buf[i] > mx) mx = s_buf[i];
			sum += s_buf[i];
			sum2 += (int32_t)s_buf[i] * s_buf[i];
		}
		int mean = n ? (int)(sum / n) : 0;
		int ac = 0;
		if (n) {
			int64_t var = sum2 / n - (int64_t)mean * mean;
			for (int k = 1; k < 20000; k++) if ((int64_t)k * k >= var) { ac = k; break; }
		}
		BK_LOGI(TAG, "[%3d] 录到 %d 样点  min=%6d max=%6d mean=%6d  AC-rms=%5d  pp=%d  → 回放\r\n",
		        round, n, mn, mx, mean, ac, mx - mn);
		play_once(n);
		rtos_delay_milliseconds(300);
	}
}

int main(void)
{
	BK_LOGI(TAG, "start\r\n");
	bk_init();
	beken_thread_t th = NULL;
	rtos_create_thread(&th, BEKEN_DEFAULT_WORKER_PRIORITY, "dmicplay",
	                   (beken_thread_function_t)probe_task, 4096, 0);
	return 0;
}
