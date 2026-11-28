// SPDX-License-Identifier: Apache-2.0
/*
 * 探针 4：ADC 子块交叉验证 + "ADC 引擎是否能带动 DMIC"
 *
 * 新思路（2026-11-28）：
 *   我们已经知道 DMIC 和 DTMF 都不出样点，怀疑"整个 AUD 数字块没有工作时钟"。
 *   但还有一个更便宜、更硬的判据没用过：**模拟 ADC**。
 *   - ADC 和 DMIC 共用同一个 AUD 数字块（同一个 CIC/抽取链、同一个 FIFO 控制器）。
 *   - 即使不接任何模拟麦克风，ADC 也会输出底噪样点 → FIFO 应该会填。
 *   - 所以：
 *       · ADC 有数据 → AUD 块是活的，问题只在 DMIC 子路径（那就要查 adc_en/共享时钟）
 *       · ADC 也没数据 → "AUD 整块没时钟"实锤，可以直接拿工单找 Beken
 *
 *   另外顺手试一个猜想：DMIC 是否要求 ADC 引擎（AUD_CONFIG.bit3）同时打开才能出数？
 *   因为寄存器手册里 ADC 与 DMIC 共用 CIC，`adc_en=0` 时 CIC 可能不跑。
 *
 * 依赖：CONFIG_AUDIO=y + CONFIG_AUDIO_ADC=y（模板默认已开）+ CONFIG_AUDIO_DMIC=y
 */
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <driver/aud_adc.h>
#include <driver/aud_dmic.h>

#define TAG "AUDXCHECK"

#define AUD_REG(o)  (*(volatile uint32_t *)(0x47800000u + (o)))
#define A_CLK_CTRL  0x08u
#define A_FIFO_ST   0x38u
#define A_CONFIG    0xC0u
#define A_DPORT     0x4Cu      /* AUD_DMIC_FIFO_PORT */
#define A_ADC_PORT  0x44u      /* AUD_ADC_FIFO_PORT = 0x11*4 */

static void dump(const char *tag)
{
	uint32_t cfg = AUD_REG(A_CONFIG);
	BK_LOGI(TAG, "  %-6s CFG=0x%08x [adc_en=%u dmic_en=%u dtmf_en=%u apll_sel=%u cic=%u div=%u] "
	             "CLKCTRL=0x%08x FST=0x%08x",
	        tag, cfg, (cfg >> 3) & 1, (cfg >> 9) & 1, (cfg >> 4) & 1,
	        (cfg >> 8) & 1, (cfg >> 10) & 3, (cfg >> 12) & 0x1F,
	        AUD_REG(A_CLK_CTRL), AUD_REG(A_FIFO_ST));
	BK_LOGI(TAG, " DMIC_PORT=0x%08x ADC_PORT=0x%08x\r\n",
	        AUD_REG(A_DPORT), AUD_REG(A_ADC_PORT));
}

/* ADC 采样轮询：直接读端口寄存器，不依赖驱动状态位 */
static int adc_poll(const char *tag, int n, int ms, int verbose)
{
	int nz = 0;
	for (int i = 0; i < n; i++) {
		uint32_t v = AUD_REG(A_ADC_PORT);
		if (v) nz++;
		if (verbose)
			BK_LOGI(TAG, "  %s[%2d] ADC_PORT=0x%08x%s\r\n", tag, i, v, v ? "" : "  <- 0");
		rtos_delay_milliseconds(ms);
	}
	return nz;
}

/* DMIC 采样轮询 */
static int dmic_poll(const char *tag, int n, int ms, int verbose)
{
	int nz = 0;
	for (int i = 0; i < n; i++) {
		uint32_t v = AUD_REG(A_DPORT);
		if (v) nz++;
		if (verbose)
			BK_LOGI(TAG, "  %s[%2d] DMIC_PORT=0x%08x%s\r\n", tag, i, v, v ? "" : "  <- 0");
		rtos_delay_milliseconds(ms);
	}
	return nz;
}

static void probe_task(void *arg)
{
	BK_LOGI(TAG, "\r\n===== AUD 交叉验证：ADC vs DMIC =====\r\n");
	dump("base");

	/* ---------- 第一步：只开 ADC（不碰 DMIC） ---------- */
	aud_adc_config_t acfg = DEFAULT_AUD_ADC_CONFIG();
	acfg.samp_rate = 16000;
	acfg.adc_chl   = AUD_ADC_CHL_L;
	acfg.clk_src   = AUD_CLK_APLL;
	BK_LOGI(TAG, "---- [1] bk_aud_adc_init(16k/APLL) ----\r\n");
	bk_err_t r1 = bk_aud_adc_init(&acfg);
	bk_err_t r2 = bk_aud_adc_start();
	BK_LOGI(TAG, "  init=%d start=%d\r\n", r1, r2);
	dump("adc_on");
	int adc_nz = adc_poll("adc", 10, 20, 1);
	BK_LOGI(TAG, "  >>> [1] ADC 非0样点=%d/10  %s\r\n", adc_nz,
	        adc_nz ? "AUD 数字块是活的！" : "ADC 也全 0 -> AUD 整块没在跑");

	/* ---------- 第二步：ADC 开着的同时开 DMIC（看共用 CIC 是否带动 DMIC） ---------- */
	BK_LOGI(TAG, "---- [2] ADC 保持开启，同时开 DMIC(32k) ----\r\n");
	aud_dmic_config_t dcfg = DEFAULT_AUD_DMIC_CONFIG();
	dcfg.samp_rate = 32000;
	dcfg.dmic_chl  = AUD_DMIC_CHL_LR;
	dcfg.clk_src   = AUD_CLK_APLL;
	bk_err_t r3 = bk_aud_dmic_init(&dcfg);
	bk_err_t r4 = bk_aud_dmic_start();
	BK_LOGI(TAG, "  dmic_init=%d dmic_start=%d\r\n", r3, r4);
	dump("both_on");
	int d_nz1 = dmic_poll("dmic", 10, 20, 1);
	int a_nz2 = adc_poll("adc ", 5, 20, 0);
	BK_LOGI(TAG, "  >>> [2] DMIC 非0=%d/10  ADC 非0=%d/5\r\n", d_nz1, a_nz2);

	/* ---------- 第三步：强制把 AUD_CONFIG.bit3(adc_en) 置 1，再读 DMIC ---------- */
	BK_LOGI(TAG, "---- [3] 强制 CFG.bit3(adc_en)=1 后再读 DMIC ----\r\n");
	AUD_REG(A_CONFIG) |= (1u << 3);
	dump("force_adc_en");
	int d_nz2 = dmic_poll("dmic", 10, 20, 1);
	BK_LOGI(TAG, "  >>> [3] DMIC 非0=%d/10\r\n", d_nz2);

	/* ---------- 第四步：常驻，方便边吹气边看两个端口 ---------- */
	BK_LOGI(TAG, "\r\n==== 常驻：每秒打印 DMIC/ADC 端口（吹气/拍手看看有没有变化）====\r\n");
	for (int s = 0; ; s++) {
		uint32_t d = AUD_REG(A_DPORT), a = AUD_REG(A_ADC_PORT);
		uint32_t cfg = AUD_REG(A_CONFIG);
		BK_LOGI(TAG, "[%3d] DMIC_PORT=0x%08x ADC_PORT=0x%08x CFG=0x%08x(adc_en=%u dmic_en=%u) FST=0x%08x\r\n",
		        s, d, a, cfg, (cfg >> 3) & 1, (cfg >> 9) & 1, AUD_REG(A_FIFO_ST));
		rtos_delay_milliseconds(1000);
	}
}

int main(void)
{
	BK_LOGI(TAG, "start\r\n");
	bk_init();
	beken_thread_t th = NULL;
	rtos_create_thread(&th, BEKEN_DEFAULT_WORKER_PRIORITY, "audx",
	                   (beken_thread_function_t)probe_task, 4096, 0);
	return 0;
}
