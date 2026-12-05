// SPDX-License-Identifier: Apache-2.0
/*
 * WS2812B 单灯：用 SPI0_MOSI(P16) 发编码后的波形，见 ke_led.h 的说明。
 */
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <stdbool.h>
#include <driver/gpio.h>
#include <driver/spi.h>

#include "kinecho_config.h"
#include "ke_led.h"

bk_err_t gpio_dev_unmap(gpio_id_t gpio_id);
bk_err_t gpio_dev_map(gpio_id_t gpio_id, gpio_dev_t dev);

#define TAG "KE-LED"

/* 每 WS2812 bit 3 个 SPI bit，24 bit -> 72 bit = 9 字节；
 * 再多发 1 字节 0x00，把 MOSI 以低电平收尾（WS2812 靠低电平 >50 µs 锁存）。 */
#define WS_FRAME_BYTES   9
#define WS_TX_BYTES      (WS_FRAME_BYTES + 2)   /* 补 2 字节 0x00 保证收尾是低电平 */
#define WS_SPI_BAUD      2400000u

static volatile ke_led_state_t s_state = KE_LED_OFF;
static volatile uint32_t s_flash_until = 0;
static volatile uint32_t s_flash_rgb = 0;      /* 单闪用的颜色 */
static uint32_t s_last_frame = 0xFFFFFFFFu;
static bool s_spi_ok = false;
static uint32_t s_frames;      /* 已发送帧数，用于诊断 */

/* 亮度（Q8）：256 = 100%。在 ws_send 里统一缩放所有灯效。 */
static volatile int32_t s_bright_q8 = 256;

/* ------------------------------------------------------------ 波形编码 */

/* '0' -> 0b100，'1' -> 0b110，高位先出 */
static inline uint8_t ws_symbol3(uint8_t one)
{
	return one ? 0x6u : 0x4u;    /* 110 / 100 */
}

static void ws_pack(uint8_t grb[3], uint8_t out[WS_TX_BYTES])
{
	os_memset(out, 0, WS_TX_BYTES);
	int bit = 0;
	for (int c = 0; c < 3; c++) {
		for (int b = 7; b >= 0; b--) {
			uint8_t sym = ws_symbol3((grb[c] >> b) & 1u);
			for (int k = 2; k >= 0; k--) {
				if ((sym >> k) & 1u) {
					out[bit >> 3] |= (uint8_t)(0x80u >> (bit & 7));
				}
				bit++;
			}
		}
	}
	/* 末尾字节保持 0x00：SPI 发完后 MOSI 一定停在低电平，LED 才能锁存这一帧 */
}

/* WS2812 靠"数据线低电平 >50 µs"锁存一帧。
 * 只靠 SPI 发完之后 MOSI 停在低电平并不可靠（引脚可能被交回/浮空，噪声会被当成数据位，
 * 表现为灯随机闪红/绿）。这里发完立刻把 P16 解复用成普通 GPIO 并输出低电平，
 * 电气上保证复位窗口，下一帧前再交回 SPI0_MOSI。 */
static void ws_pin_to_spi(void)
{
	gpio_dev_map(KE_PIN_LED, GPIO_DEV_SPI0_MOSI);
}

static void ws_pin_force_low(void)
{
	gpio_dev_unmap(KE_PIN_LED);
	bk_gpio_disable_input(KE_PIN_LED);
	bk_gpio_enable_output(KE_PIN_LED);
	bk_gpio_set_output_low(KE_PIN_LED);
}

static void ws_send(uint8_t r, uint8_t g, uint8_t b)
{
	/* 亮度统一在这里缩放：灯效代码只关心颜色，不用操心亮度 */
	r = (uint8_t)(((int32_t)r * s_bright_q8) >> 8);
	g = (uint8_t)(((int32_t)g * s_bright_q8) >> 8);
	b = (uint8_t)(((int32_t)b * s_bright_q8) >> 8);

	uint8_t grb[3] = {g, r, b};      /* WS2812B 帧顺序是 GRB */
	uint8_t buf[WS_TX_BYTES];

	if (!s_spi_ok) {
		return;
	}
	ws_pack(grb, buf);

	ws_pin_to_spi();
	bk_spi_write_bytes(SPI_ID_0, buf, WS_TX_BYTES);
	ws_pin_force_low();

	/* 收尾拉低 1 ms（远大于 50 µs），确保 LED 锁存这一帧 */
	rtos_delay_milliseconds(1);

	s_frames++;
}

/* ------------------------------------------------------------ 灯效计算 */

/* 0..max 的三角波（预留：以后想恢复呼吸灯效果时用） */
static uint8_t __attribute__((unused)) breathe(uint32_t t, uint32_t period, uint8_t max)
{
	uint32_t half = period / 2;
	uint32_t x = t % period;
	if (x > half) {
		x = period - x;
	}
	return (uint8_t)((x * (uint32_t)max) / half);
}

static void render(void)
{
	uint32_t t = rtos_get_time();
	uint8_t r = 0, g = 0, b = 0;

	if (s_flash_until && (int32_t)(s_flash_until - t) > 0) {
		r = (uint8_t)(s_flash_rgb >> 16);
		g = (uint8_t)(s_flash_rgb >> 8);
		b = (uint8_t)s_flash_rgb;
	} else {
		s_flash_until = 0;
		switch (s_state) {
		case KE_LED_WIFI:
			if (t % 1000 < 300) { r = 120; g = 55; b = 0; }   /* 琥珀 */
			break;
		case KE_LED_SETUP:
			/* 琥珀三闪 / 2 s：与“连 Wi-Fi 慢闪”区分开。一个灯要表达
			 * “地址错了/没配对”是不可能的，所以只能靠节奏 + 串口日志。 */
			if ((t % 2000) < 120 || ((t % 2000) >= 280 && (t % 2000) < 400)
			    || ((t % 2000) >= 560 && (t % 2000) < 680)) {
				r = 120; g = 55; b = 0;
			}
			break;
		case KE_LED_REC:
			r = 160; g = 8; b = 0;
			break;
		case KE_LED_NEW:
			/* 稳定暗绿，不做呼吸：呼吸要 50 fps 发帧，任何一帧错位都会看着像"乱闪" */
			g = 55;
			break;
		case KE_LED_PLAY:
			r = 10; g = 110; b = 0;
			break;
		case KE_LED_ERROR:
			if (t % 1400 < 150 || (t % 1400 >= 300 && t % 1400 < 450)) { r = 150; g = 0; b = 0; }
			break;
		case KE_LED_OFF:
		default:
			break;
		}
	}

	if (s_frames && s_frames % 200 == 0) {
		KE_LOG("led: 已发 %u 帧\r\n", (unsigned)s_frames);
	}

	uint32_t frame = ((uint32_t)r << 16) | ((uint32_t)g << 8) | b;
	if (frame != s_last_frame) {
		s_last_frame = frame;
		ws_send(r, g, b);
	}
}

/* ------------------------------------------------------------ 对外接口 */

void ke_led_init(void)
{
	bk_spi_driver_init();

	spi_config_t cfg = {0};
	cfg.role      = SPI_ROLE_MASTER;
	cfg.bit_width = SPI_BIT_WIDTH_8BITS;
	cfg.polarity  = SPI_POLARITY_LOW;     /* 空闲低电平，MOSI 收尾自然是低 */
	cfg.phase     = SPI_PHASE_1ST_EDGE;
	cfg.wire_mode = SPI_4WIRE_MODE;
	cfg.bit_order = SPI_MSB_FIRST;
	cfg.baud_rate = WS_SPI_BAUD;
#if (CONFIG_SPI_DMA)
	cfg.dma_mode = SPI_DMA_MODE_DISABLE;
#endif

	bk_err_t ret = bk_spi_init(SPI_ID_0, &cfg);
	s_spi_ok = (ret == BK_OK);
	KE_LOG("led: spi0(P16=SPI0_MOSI) init=%d baud=%u\r\n", ret, WS_SPI_BAUD);
	if (!s_spi_ok) {
		KE_LOG("led: SPI 初始化失败，灯不可用\r\n");
		return;
	}

	s_last_frame = 0xFFFFFFFFu;
	ws_send(0, 0, 0);
	rtos_delay_milliseconds(2);
	ws_send(0, 0, 0);
	KE_LOG("led: 初始化帧已发，引脚停在低电平\r\n");
}

static const char *state_name(ke_led_state_t st)
{
	switch (st) {
	case KE_LED_OFF:   return "熄灭";
	case KE_LED_WIFI:  return "琥珀慢闪(连Wi-Fi)";
	case KE_LED_SETUP: return "琥珀三闪(待配对)";
	case KE_LED_REC:   return "红常亮(录音)";
	case KE_LED_NEW:   return "绿呼吸(有新留言)";
	case KE_LED_PLAY:  return "绿常亮(播放中)";
	case KE_LED_ERROR: return "红双闪(出错)";
	default:           return "?";
	}
}

void ke_led_set_state(ke_led_state_t st)
{
	if (s_state != st) {
		KE_LOG("灯效 -> %s\r\n", state_name(st));
	}
	s_state = st;
}

static void flash(uint8_t r, uint8_t g, uint8_t b, uint32_t ms)
{
	s_flash_rgb = ((uint32_t)r << 16) | ((uint32_t)g << 8) | b;
	s_flash_until = rtos_get_time() + ms;
}

void ke_led_set_brightness(int pct)
{
	if (pct < 0) {
		pct = 0;
	}
	if (pct > 100) {
		pct = 100;
	}
	s_bright_q8 = (int32_t)(pct * 256 / 100);
	s_last_frame = 0xFFFFFFFFu;      /* 逼下一拍重画，改亮度立刻可见 */
	KE_LOG("灯亮度 -> %d%%\r\n", pct);
}

int ke_led_brightness(void)
{
	return (int)(s_bright_q8 * 100 / 256);
}

void ke_led_flash_green(void)
{
	flash(0, 60, 0, 150);
}

void ke_led_flash_red(void)
{
	flash(150, 0, 0, 200);
}

void ke_led_task(void *arg)
{
	(void)arg;
	while (1) {
		render();
		rtos_delay_milliseconds(20);
	}
}
