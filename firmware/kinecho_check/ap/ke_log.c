// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/str.h>
#include <stdarg.h>
#include <stdio.h>

#include "bk_ef.h"

#include "ke_log.h"

#define TAG      "KE-LOG"
#define LOG_KEY  "kelog"

#define KE_LOG_RING 2048

static char s_ring[KE_LOG_RING];
static volatile uint32_t s_head;      /* 写入位置 */
static volatile uint32_t s_tail;      /* 读取位置 */
static volatile int s_level = KE_LOG_INFO;

static const char *const s_names[] = {"off", "error", "warn", "info", "debug"};

/* ---------------------------------------------------------------- 环形缓冲 */

/* 满了就从 tail 丢最旧的：日志比业务次要，宁可缺行也不阻塞 */
static void ring_put(const char *data, int len)
{
	uint32_t irq = rtos_enter_critical();
	for (int i = 0; i < len; i++) {
		uint32_t next = (s_head + 1) % KE_LOG_RING;
		if (next == s_tail) {
			s_tail = (s_tail + 1) % KE_LOG_RING;
		}
		s_ring[s_head] = data[i];
		s_head = next;
	}
	rtos_exit_critical(irq);
}

int ke_log_take(char *out, int cap)
{
	int n = 0;
	uint32_t irq = rtos_enter_critical();
	while (n < cap && s_tail != s_head) {
		out[n++] = s_ring[s_tail];
		s_tail = (s_tail + 1) % KE_LOG_RING;
	}
	rtos_exit_critical(irq);
	return n;
}

/* ---------------------------------------------------------------- 等级 */

void ke_log_init(void)
{
	uint8_t lvl = KE_LOG_INFO;
	int n = bk_get_env_enhance(LOG_KEY, &lvl, sizeof(lvl));
	if (n == (int)sizeof(lvl) && lvl <= KE_LOG_DEBUG) {
		s_level = lvl;
	}
	BK_LOGI(TAG, "日志等级：%s\r\n", ke_log_level_name(s_level));
}

bool ke_log_set_level(int level)
{
	if (level < KE_LOG_OFF || level > KE_LOG_DEBUG) {
		return false;
	}
	uint8_t lvl = (uint8_t)level;
	s_level = level;
	if (bk_set_env_enhance(LOG_KEY, &lvl, sizeof(lvl)) != EF_NO_ERR) {
		BK_LOGW(TAG, "日志等级没写进 flash（本次仍然生效）\r\n");
		return false;
	}
	BK_LOGI(TAG, "日志等级改为：%s\r\n", ke_log_level_name(level));
	return true;
}

int ke_log_level(void)
{
	return s_level;
}

const char *ke_log_level_name(int level)
{
	if (level < 0 || level > KE_LOG_DEBUG) {
		return "?";
	}
	return s_names[level];
}

/* ---------------------------------------------------------------- 输出 */

void ke_log_printf(int level, const char *fmt, ...)
{
	if (level > s_level) {
		return;
	}

	char buf[224];
	va_list ap;
	va_start(ap, fmt);
	int n = vsnprintf(buf, sizeof(buf), fmt, ap);
	va_end(ap);
	if (n <= 0) {
		return;
	}
	if (n >= (int)sizeof(buf)) {
		n = (int)sizeof(buf) - 1;
	}

	/* 串口：保持和原来 KE_LOG 一样带 "KINE" 标签，方便和老日志对照 */
	BK_LOGI("KINE", "%s", buf);
	ring_put(buf, n);
}
