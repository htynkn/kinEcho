// SPDX-License-Identifier: Apache-2.0
/*
 * 探针 5（重大结论之后）：DMIC 出数据的最小条件 + 声学响应测试
 *
 * 2026-11-28 的突破：探针 4 里先 `bk_aud_adc_init/start`（把 AUD_CONFIG.bit3 adc_en 置 1）之后，
 * **DMIC 立刻开始出样点**（`AUD_DMIC_FPORT` 读到 0x0aa20a9e / 0x25a024c0 / 0x06c40649 …）。
 * 说明之前"整个 AUD 块没时钟"的判断是错的：AUD 是活的，**DMIC 只是缺了共享 CIC/ADC 引擎的使能**。
 *
 * 本探针要回答两件事：
 *   [1] 最小条件是什么？只 `dmic_en=1` + 手工把 `adc_en`(bit3) 置 1（不走 ADC 驱动）够不够？
 *   [2] 有了真样点之后，**麦克风对声音有没有响应**（对着吹气/说话看 rms/min/max）？
 *
 * 打印格式：每 0.25 秒统计一次 L 通道（低 16 位，有符号）的 min/max/rms，
 * 同时给出 R 通道（高 16 位）。有声音时 rms 会明显抬头。
 */
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <driver/aud_dmic.h>
#include <driver/aud_adc.h>

#define TAG "DMICSND"

#define AUD_REG(o)  (*(volatile uint32_t *)(0x47800000u + (o)))
#define A_CLK_CTRL  0x08u
#define A_FIFO_ST   0x38u
#define A_CONFIG    0xC0u
#define A_DMIC_PORT 0x4Cu

static void probe_task(void *arg)
{
	aud_dmic_config_t dcfg = DEFAULT_AUD_DMIC_CONFIG();
	dcfg.samp_rate = 32000;
	dcfg.dmic_chl  = AUD_DMIC_CHL_LR;
	dcfg.clk_src   = AUD_CLK_APLL;

	BK_LOGI(TAG, "\r\n===== DMIC 最小条件 + 声学响应 =====\r\n");
	BK_LOGI(TAG, "[1] bk_aud_dmic_init(32k) = %d，start = %d\r\n",
	        bk_aud_dmic_init(&dcfg), bk_aud_dmic_start());
	BK_LOGI(TAG, "    只 dmic_en=1 时: CFG=0x%08x FST=0x%08x PORT=0x%08x\r\n",
	        AUD_REG(A_CONFIG), AUD_REG(A_FIFO_ST), AUD_REG(A_DMIC_PORT));

	/* 最小条件试验：只把共享 CIC/ADC 引擎使能位（bit3）置 1，不动 ADC 驱动 */
	BK_LOGI(TAG, "[2] 手工置 AUD_CONFIG.bit3(adc_en)=1，再读 10 次端口\r\n");
	AUD_REG(A_CONFIG) |= (1u << 3);
	rtos_delay_milliseconds(50);
	int nz = 0;
	for (int i = 0; i < 10; i++) {
		uint32_t v = AUD_REG(A_DMIC_PORT);
		if (v) nz++;
		BK_LOGI(TAG, "    port[%2d]=0x%08x%s\r\n", i, v, v ? "" : "   <- 0");
		rtos_delay_milliseconds(10);
	}
	BK_LOGI(TAG, "    >>> 只靠 bit3 的非0样本 = %d/10  CFG=0x%08x\r\n",
	        nz, AUD_REG(A_CONFIG));

	if (nz == 0) {
		BK_LOGI(TAG, "[2b] 不够，退回 ADC 驱动路径（bk_aud_adc_init/start）\r\n");
		aud_adc_config_t acfg = DEFAULT_AUD_ADC_CONFIG();
		acfg.samp_rate = 16000;
		acfg.clk_src   = AUD_CLK_APLL;
		BK_LOGI(TAG, "    adc_init=%d adc_start=%d\r\n",
		        bk_aud_adc_init(&acfg), bk_aud_adc_start());
		rtos_delay_milliseconds(50);
		for (int i = 0; i < 5; i++) {
			BK_LOGI(TAG, "    port[%2d]=0x%08x  CFG=0x%08x\r\n",
			        i, AUD_REG(A_DMIC_PORT), AUD_REG(A_CONFIG));
			rtos_delay_milliseconds(10);
		}
	}

	BK_LOGI(TAG, "\r\n==== [3] 声学响应：每 0.25s 统计一次，请吹气/说话/拍手 ====\r\n");
	BK_LOGI(TAG, "     (L = 低16位, R = 高16位；安静时 rms 很小，有声时明显抬头)\r\n");

	for (int s = 0; ; s++) {
		int16_t lmin = 32767, lmax = -32768, rmin = 32767, rmax = -32768;
		int64_t lsum2 = 0, rsum2 = 0;
		int n = 0;
		uint32_t t0 = rtos_get_time();
		while (rtos_get_time() - t0 < 250) {          /* 0.25 s 一窗 */
			uint32_t v = AUD_REG(A_DMIC_PORT);
			int16_t l = (int16_t)(v & 0xFFFF);
			int16_t r = (int16_t)(v >> 16);
			if (l < lmin) lmin = l;
			if (l > lmax) lmax = l;
			if (r < rmin) rmin = r;
			if (r > rmax) rmax = r;
			lsum2 += (int32_t)l * l;
			rsum2 += (int32_t)r * r;
			n++;
		}
		if (n == 0) n = 1;
		int lrms = 0, rrms = 0;
		int64_t lm = lsum2 / n, rm = rsum2 / n;
		for (int k = 1; k < 8000; k++) {
			if ((int64_t)k * k >= lm) { lrms = k; break; }
		}
		for (int k = 1; k < 8000; k++) {
			if ((int64_t)k * k >= rm) { rrms = k; break; }
		}
		BK_LOGI(TAG, "[%3d] n=%5d  L: min=%6d max=%6d rms=%5d | R: min=%6d max=%6d rms=%5d  %s\r\n",
		        s, n, lmin, lmax, lrms, rmin, rmax, rrms,
		        (lrms > 300 || rrms > 300) ? "<<< 有声音！" : "");
	}
}

int main(void)
{
	BK_LOGI(TAG, "start\r\n");
	bk_init();
	beken_thread_t th = NULL;
	rtos_create_thread(&th, BEKEN_DEFAULT_WORKER_PRIORITY, "dmicsnd",
	                   (beken_thread_function_t)probe_task, 4096, 0);
	return 0;
}
