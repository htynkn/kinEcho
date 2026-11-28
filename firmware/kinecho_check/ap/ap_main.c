// SPDX-License-Identifier: Apache-2.0
/*
 * KinEcho 麦克风：密度包络实时打印（客观判断有没有声学响应）
 *
 * 每 10ms 统计一次 PDM 比特密度（约 4080 比特/窗，噪声 ±0.4%），
 * 打印相对 50% 的偏离（单位 0.01%）：
 *   安静 -> 数字在 ±40 内随机抖动（纯噪声）
 *   说话 -> 数字明显变大（±100 以上），并伴随 LED 变绿
 *
 * CLK 用 GPIO 直接翻转，约 408kHz（规格 150~4800kHz），占空比补到 ~50%。
 */
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <driver/gpio.h>
#include <driver/spi.h>
#include <driver/i2s.h>
#include <driver/uart.h>

bk_err_t gpio_dev_map(gpio_id_t gpio_id, gpio_dev_t dev);
bk_err_t gpio_dev_unmap(gpio_id_t gpio_id);

#define TAG "MICENV"

#define KIN_WS2812   GPIO_16
#define KIN_AMP_CTRL GPIO_19
#define KIN_DMIC_CLK 8
#define KIN_DMIC_DAT 9

#define GPIO_REG_BASE 0x44000400u
#define GPREG(n)      (GPIO_REG_BASE + ((n) << 2))

#define F_MIN_KHZ 150
#define F_MAX_KHZ 4800

static volatile uint32_t *s_clk, *s_dat;
static uint32_t s_clk_hi, s_clk_lo, s_k;
static uint32_t s_win_cycles = 4080;    /* 10ms 对应的 CLK 周期数 */

static void led_init(void)
{
	gpio_dev_unmap(KIN_WS2812);
	gpio_dev_map(KIN_WS2812, GPIO_DEV_SPI0_MOSI);
	bk_spi_driver_init();
	spi_config_t c = {0};
	c.role = SPI_ROLE_MASTER; c.bit_width = SPI_BIT_WIDTH_8BITS;
	c.polarity = SPI_POLARITY_LOW; c.phase = SPI_PHASE_1ST_EDGE;
	c.wire_mode = SPI_3WIRE_MODE; c.bit_order = SPI_MSB_FIRST; c.baud_rate = 2400000;
#if (CONFIG_SPI_DMA)
	c.dma_mode = SPI_DMA_MODE_DISABLE;
#endif
	bk_spi_init(SPI_ID_0, &c);
}

static void led_set(uint8_t r, uint8_t g, uint8_t b)
{
	uint8_t o[9] = {0}; uint32_t v = ((uint32_t)g << 16) | ((uint32_t)r << 8) | b;
	int k = 0;
	for (int i = 23; i >= 0; i--) {
		int one = (v >> i) & 1, bits[3] = {1, one, 0};
		for (int j = 0; j < 3; j++) { if (bits[j]) o[k >> 3] |= (0x80 >> (k & 7)); k++; }
	}
	bk_spi_write_bytes(SPI_ID_0, o, sizeof(o));
	rtos_delay_milliseconds(1);
}

/* 极简数字转字符串，避免引入 stdio */
static int put_uint(char *p, uint32_t v, int width)
{
	char t[12];
	int n = 0;
	if (v == 0) t[n++] = '0';
	while (v) { t[n++] = '0' + (v % 10); v /= 10; }
	int pad = width - n;
	int o = 0;
	while (pad-- > 0) p[o++] = ' ';
	while (n) p[o++] = t[--n];
	return o;
}

static void mic_pins_init(void)
{
	gpio_dev_unmap(KIN_DMIC_CLK);
	bk_gpio_disable_input(KIN_DMIC_CLK);
	bk_gpio_disable_pull(KIN_DMIC_CLK);
	bk_gpio_enable_output(KIN_DMIC_CLK);
	bk_gpio_set_output_low(KIN_DMIC_CLK);

	gpio_dev_unmap(KIN_DMIC_DAT);
	bk_gpio_disable_output(KIN_DMIC_DAT);
	bk_gpio_disable_pull(KIN_DMIC_DAT);
	bk_gpio_enable_input(KIN_DMIC_DAT);

	s_clk = (volatile uint32_t *)GPREG(KIN_DMIC_CLK);
	s_dat = (volatile uint32_t *)GPREG(KIN_DMIC_DAT);
	uint32_t c = *s_clk;
	s_clk_hi = c | 0x2u;
	s_clk_lo = c & ~0x2u;
}

static inline void burn_k(uint32_t k) { while (k--) __asm__ volatile("nop;nop;nop;nop"); }
static inline void burn_hi_extra(void)
{
	for (int i = 0; i < 2; i++) __asm__ volatile("nop;nop;nop;nop");
}

static uint32_t freq_khz(uint32_t k)
{
	volatile int d = 0;
	uint32_t t0 = rtos_get_time();
	for (int i = 0; i < 20000; i++) {
		*s_clk = s_clk_hi; burn_k(k); burn_hi_extra();
		d += (*s_dat & 0x1u);
		*s_clk = s_clk_lo; burn_k(k);
		d += (*s_dat & 0x1u);
	}
	uint32_t dt = rtos_get_time() - t0;
	return 20000u / (dt ? dt : 1);
}

static bk_err_t speaker_init(void)
{
	bk_err_t ret;
	gpio_dev_unmap(KIN_AMP_CTRL);
	bk_gpio_disable_input(KIN_AMP_CTRL);
	bk_gpio_enable_output(KIN_AMP_CTRL);
	bk_gpio_set_output_high(KIN_AMP_CTRL);
	ret = bk_i2s_driver_init();
	i2s_config_t cfg = DEFAULT_I2S_CONFIG();
	cfg.samp_rate = I2S_SAMP_RATE_8000;
	ret |= bk_i2s_init(I2S_GPIO_GROUP_1, &cfg);
	if (ret == BK_OK) { bk_i2s_set_role(I2S_ROLE_MASTER); bk_i2s_enable(I2S_ENABLE); }
	return ret;
}

/* 一个 10ms 窗口：返回相对 50% 的偏离（0.01% 单位），高/低相位各一个 */
static void window(int *dh, int *dl)
{
	uint32_t oh = 0, ol = 0;
	for (uint32_t i = 0; i < s_win_cycles; i++) {
		*s_clk = s_clk_hi; burn_k(s_k); burn_hi_extra();
		oh += (*s_dat & 0x1u) ? 1 : 0;
		*s_clk = s_clk_lo; burn_k(s_k);
		ol += (*s_dat & 0x1u) ? 1 : 0;
	}
	int a = (int)(oh * 10000 / s_win_cycles) - 5000;
	int b = (int)(ol * 10000 / s_win_cycles) - 5000;
	*dh = a < 0 ? -a : a;
	*dl = b < 0 ? -b : b;
}

static void env_task(void *arg)
{
	BK_LOGI(TAG, "\r\n==========================================\r\n");
	BK_LOGI(TAG, "  麦克风密度包络（每 10ms 一个数，单位 0.01%% 偏离）\r\n");
	BK_LOGI(TAG, "  安静 -> 数字在 40 上下跳；说话 -> 明显变大\r\n");
	BK_LOGI(TAG, "==========================================\r\n");

	led_init(); led_set(35, 35, 0);
	mic_pins_init();
	speaker_init();

	/* 标定最快可用频率 */
	uint32_t bk = 0xFFFFFFFF, bkhz = 0;
	for (uint32_t k = 0; k <= 8; k++) {
		uint32_t khz = freq_khz(k);
		if (khz >= F_MIN_KHZ && khz <= F_MAX_KHZ) {
			bk = k; bkhz = khz;   /* 取最快的（k 最小） */
			break;
		}
	}
	if (bk == 0xFFFFFFFF) {
		BK_LOGI(TAG, "!! 标定失败\r\n");
		led_set(70, 0, 0);
		for (;;) rtos_delay_milliseconds(5000);
	}
	s_k = bk;
	s_win_cycles = bkhz * 10;          /* 10ms -> cycles */
	BK_LOGI(TAG, "CLK≈%u kHz，每窗口 %u 周期（≈10ms）\r\n", bkhz, s_win_cycles);

	for (int sec = 0; ; sec++) {
		char line[200];
		int pos = 0;
		int sec_max = 0;
		uint32_t sumsq = 0;
		int nwin = 0, nbig = 0;

		/* 1 秒 = 100 个 10ms 窗口，每行打 20 个，共 5 行 */
		for (int row = 0; row < 5; row++) {
			pos = 0;
			line[pos++] = '@';
			pos += put_uint(line + pos, sec, 3);
			line[pos++] = '.';
			pos += put_uint(line + pos, row * 20, 2);
			line[pos++] = ' ';
			line[pos++] = ' ';
			for (int c = 0; c < 20; c++) {
				int dh, dl;
				window(&dh, &dl);
				int m = dh > dl ? dh : dl;
				if (m > sec_max) sec_max = m;
				sumsq += (uint32_t)m * m;
				nwin++;
				if (m > 150) nbig++;
				pos += put_uint(line + pos, m, 4);
			}
			line[pos] = 0;
			BK_LOGI(TAG, "%s\r\n", line);
		}
		/* 静音基线：单窗口噪声 σ≈39；RMS(静)≈39，超 150 的窗口数≈0
		 * 有声音：RMS 明显升高，超阈窗口数大幅增加 */
		uint32_t rms = 0;
		if (nwin) {
			uint32_t v = sumsq / nwin;
			for (uint32_t r = 1; r < 400; r++)
				if (r * r >= v) { rms = r; break; }
		}
		BK_LOGI(TAG, "        RMS=%-4u 超150窗口=%d/%-3d 峰值=%d  %s\r\n",
		        rms, nbig, nwin, sec_max,
		        nbig >= 3 ? "<<< 有声音 ✅" : "静音(噪声基线 RMS≈39)");

		if (nbig >= 3)      led_set(0, 70, 0);
		else if (nbig >= 1) led_set(40, 30, 0);
		else                led_set(70, 0, 0);
	}
}

int main(void)
{
	bk_init();
	BK_LOGI(TAG, "mic envelope started\r\n");
	beken_thread_t th = NULL;
	rtos_create_thread(&th, BEKEN_DEFAULT_WORKER_PRIORITY, "micenv",
	                   (beken_thread_function_t)env_task, 4096, 0);
	return 0;
}
