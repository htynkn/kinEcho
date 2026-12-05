// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <driver/gpio.h>

#include "kinecho_config.h"
#include "ke_keys.h"

bk_err_t gpio_dev_unmap(gpio_id_t gpio_id);

#define TAG "KE-KEY"

/* 时间戳消抖：电平保持 20 ms 不变才算数。
 * 之前用"连续 3 次采样"计数，采样间隔取决于主循环（长轮询时约 40 ms 一次），
 * 于是实际消抖窗口变成 120 ms，短拍一下就被吞掉了。 */
#define KE_KEY_DEBOUNCE_MS 20

typedef struct {
	uint8_t raw;          /* 最近一次读到的电平：1=按下 */
	uint8_t stable;       /* 消抖后的电平 */
	uint8_t inited;
	uint8_t press_edge;
	uint8_t release_edge;
	uint32_t changed_ms;  /* 电平最后一次变化的时刻 */
} key_ctx_t;

static const gpio_id_t s_pins[KE_KEY_COUNT] = {KE_PIN_KEY1, KE_PIN_KEY2};
static key_ctx_t s_ctx[KE_KEY_COUNT];

/* 读一次并推进消抖状态机。阻塞循环里调用 ke_key_raw_down() 也会走到这里，
 * 所以长轮询/放音期间按键状态也是新鲜的。 */
static void scan_one(int i)
{
	key_ctx_t *k = &s_ctx[i];
	uint32_t now = rtos_get_time();
	uint8_t raw = (bk_gpio_get_input(s_pins[i]) == 0) ? 1 : 0;

	if (!k->inited) {
		k->inited = 1;
		k->raw = raw;
		k->stable = raw;
		k->changed_ms = now;
		return;
	}
	if (raw != k->raw) {
		k->raw = raw;
		k->changed_ms = now;
		return;
	}
	if (k->stable != raw && (uint32_t)(now - k->changed_ms) >= KE_KEY_DEBOUNCE_MS) {
		k->stable = raw;
		if (raw) {
			k->press_edge = 1;
		} else {
			k->release_edge = 1;
		}
		KE_LOG("%s 状态 -> %s\r\n", i == KE_KEY_1 ? "KEY1" : "KEY2",
		       raw ? "按下" : "松开");
	}
}

bool ke_key_raw_down(ke_key_id_t id)
{
	if ((int)id < 0 || id >= KE_KEY_COUNT) {
		return false;
	}
	scan_one(id);
	return s_ctx[id].raw != 0;
}

void ke_keys_log_raw(const char *why)
{
	KE_LOG("keys raw [%s]: KEY1(P%d)=%d KEY2(P%d)=%d  (1=高=松开, 0=低=按下)\r\n",
	       why,
	       KE_PIN_KEY1, bk_gpio_get_input(KE_PIN_KEY1),
	       KE_PIN_KEY2, bk_gpio_get_input(KE_PIN_KEY2));
}

void ke_keys_init(void)
{
	for (int i = 0; i < KE_KEY_COUNT; i++) {
		/* 关键：模组默认把 P3/P4 复用成 SPI1_CSN / SPI1_MOSI（见 usr_gpio_cfg.h）。
		 * 不先 unmap 就直接读，读到的是外设口的输入值（一直是 0），
		 * 表现就是"按键没反应 / 一上电就自己开始录音"。 */
		gpio_dev_unmap(s_pins[i]);
		bk_gpio_enable_input(s_pins[i]);
		bk_gpio_pull_up(s_pins[i]);
		os_memset(&s_ctx[i], 0, sizeof(s_ctx[i]));
	}
	KE_LOG("keys init: KEY1=P%d KEY2=P%d（消抖 %d ms）\r\n",
	       KE_PIN_KEY1, KE_PIN_KEY2, KE_KEY_DEBOUNCE_MS);
	ke_keys_log_raw("init");
	ke_keys_poll();
}

void ke_keys_poll(void)
{
	for (int i = 0; i < KE_KEY_COUNT; i++) {
		scan_one(i);
	}
}

bool ke_keys_down(ke_key_id_t id)
{
	return (id >= 0 && id < KE_KEY_COUNT) ? s_ctx[id].stable != 0 : false;
}

bool ke_keys_take_press(ke_key_id_t id)
{
	if (id < 0 || id >= KE_KEY_COUNT || !s_ctx[id].press_edge) {
		return false;
	}
	s_ctx[id].press_edge = 0;
	return true;
}

bool ke_keys_take_release(ke_key_id_t id)
{
	if (id < 0 || id >= KE_KEY_COUNT || !s_ctx[id].release_edge) {
		return false;
	}
	s_ctx[id].release_edge = 0;
	return true;
}
