// Copyright 2020-2021 Beken
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <components/shell_task.h>
#include <modules/pm.h>
#include <driver/pwr_clk.h>
#include "bk_api_ipc_test.h"

extern void rtos_set_user_app_entry(beken_thread_function_t entry);
extern void bk_set_jtag_mode(uint32_t cpu_id, uint32_t group_id);

/*
 * 跨核对照探针（CP 核）
 *
 * 背景：AP 侧把 AUD（DMIC/DTMF）能配的都配了，AUD_CLK_CTRL/aud_cken/cksel_aud/pwdaudpll
 * 全部核对为正确值，但 FIFO 一个样点都不出 —— 只有 I2S 正常。
 *
 * 这里只做寄存器级观测，不碰音频驱动（CP 侧的 audio HAL 本身是残缺的：
 * cp/middleware/soc/common/hal/ 下只有 aud_ll_macro_def.h，缺 aud_hal.c/aud_hal.h，
 * uac_driver.c 还依赖 USB 组件，所以 CONFIG_AUDIO 在 CP 上根本编不过）。
 *
 * 要看的是四件事：
 *   1) CP 自己的 cpu_device_clk_enable（0x44010030）bit30 = aud_cken 是什么值
 *      —— AP 写的是 AP 自己那份寄存器，音频 IP 到底被哪一份门控，这是关键；
 *   2) CP 自己 clk_div_mode1 bit25 = cksel_aud；
 *   3) CP 侧 ana_reg5 bit13 = pwdaudpll；
 *   4) CP 直接把 aud_cken 拉起来之后，AP 侧读 FIFO 会不会开始有数据。
 */
/* 1 = 打开 CP 核时钟位观测探针（排查用，会每 3 秒刷一行）；正常固件保持 0 */
#define KE_CP_AUDIO_PROBE 0

#define CP_TAG      "CPAUDIO"
#define CP_CLK_EN   (*(volatile uint32_t *)0x44010030u)
#define CP_CLK_DIV1 (*(volatile uint32_t *)0x44010020u)
#define CP_ANA_REG5 (*(volatile uint32_t *)0x44010114u)
#define CP_AUD(o)   (*(volatile uint32_t *)(0x47800000u + (o)))
#define CP_CKSEL_AUD_BIT 25u

static void cp_audio_probe(void *arg)
{
	BK_LOGI(CP_TAG, "\r\n==== CP 核时钟位观测 ====\r\n");
	BK_LOGI(CP_TAG, "  CP before: CLK_EN=0x%08x(bit30 aud_cken=%u) CLK_DIV1=0x%08x(cksel_aud=%u) "
	                "ana_reg5=0x%08x(pwdaudpll=%u)\r\n",
	        CP_CLK_EN, (CP_CLK_EN >> 30) & 1, CP_CLK_DIV1, (CP_CLK_DIV1 >> CP_CKSEL_AUD_BIT) & 1,
	        CP_ANA_REG5, (CP_ANA_REG5 >> 13) & 1);
	BK_LOGI(CP_TAG, "  CP 读 AUD 寄存器: CLK_CTRL=0x%08x CFG=0x%08x FIFO_ST=0x%08x DPORT=0x%08x\r\n",
	        CP_AUD(0x08), CP_AUD(0xC0), CP_AUD(0x38), CP_AUD(0x4C));

	/* CP 直接把自己这份 aud_cken 拉起来（不经过 mailbox，纯本核寄存器） */
	CP_CLK_EN |= (1u << 30);
	CP_CLK_DIV1 |= (1u << CP_CKSEL_AUD_BIT);
	rtos_delay_milliseconds(2);
	BK_LOGI(CP_TAG, "  CP 置位后: CLK_EN=0x%08x(bit30=%u) CLK_DIV1=0x%08x(cksel_aud=%u)\r\n",
	        CP_CLK_EN, (CP_CLK_EN >> 30) & 1, CP_CLK_DIV1, (CP_CLK_DIV1 >> CP_CKSEL_AUD_BIT) & 1);

	/* 再走一次 CP 自己的 PM 接口（CP 上是直写，不发 mailbox） */
	BK_LOGI(CP_TAG, "  CP pm_clock_ctrl(AUDIO,UP)=%d\r\n",
	        bk_pm_clock_ctrl(PM_CLK_ID_AUDIO, PM_CLK_CTRL_PWR_UP));

	for (int i = 0; ; i++) {
		BK_LOGI(CP_TAG, "  [%3d] CLK_EN=0x%08x CLK_CTRL=0x%08x FIFO_ST=0x%08x DPORT=0x%08x\r\n",
		        i, CP_CLK_EN, CP_AUD(0x08), CP_AUD(0x38), CP_AUD(0x4C));
		rtos_delay_milliseconds(3000);
	}
}

void user_app_main(void) {
#if KE_CP_AUDIO_PROBE
	beken_thread_t th = NULL;
	rtos_create_thread(&th, BEKEN_DEFAULT_WORKER_PRIORITY, "cpaudio",
	                   (beken_thread_function_t)cp_audio_probe, 4096, 0);
#endif
	// start smp(cpu1, cpu2)
	bk_pm_module_vote_boot_cp1_ctrl(PM_BOOT_CP1_MODULE_NAME_APP,PM_POWER_MODULE_STATE_ON);
}

int main(void)
{
	rtos_set_user_app_entry((beken_thread_function_t)user_app_main);
	bk_init();

#if (BK_IPC_UT_TEST)
	bk_ipc_test_init();
#endif

	return 0;
}
