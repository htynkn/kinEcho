// SPDX-License-Identifier: Apache-2.0
/*
 * 最小二分固件（B 方案第二步用）
 *
 * 目的：判断"AP 侧完全没日志"是【CONFIG_ADK / FREERTOS_USE_QUEUE_SETS 这套配置】
 * 导致 AP 起不来，还是【stream 探针代码】里某一步挂了。
 *
 * 这个 main 只做三件事：bk_init() -> 打印 -> 每秒打一个心跳，完全不碰 ADK / audio /
 * media_service。若它也没日志，就说明是配置层面把 AP 打死了。
 */
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>

#define TAG "APBOOT"

int main(void)
{
	BK_LOGI(TAG, "=== main() 进入（bk_init 之前）===\r\n");
	bk_init();
	BK_LOGI(TAG, "=== bk_init() 完成，AP 活着 ===\r\n");

	for (int i = 0; ; i++) {
		BK_LOGI(TAG, "心跳 %d  (uptime=%u ms)\r\n", i, rtos_get_time());
		rtos_delay_milliseconds(1000);
	}
	return 0;
}
