// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <os/str.h>
#include <stdlib.h>

#include "cli.h"
#include "lwip/ip_addr.h"

#include "kinecho_config.h"
#include "ke_config.h"
#include "ke_audio.h"
#include "ke_led.h"
#include "ke_log.h"
#include "ke_cli.h"

#define TAG "KE-CLI"

#define KE_CLAIM_CODE_LEN 16

/* CLI 任务 -> app_task 的一次性请求（只写一次，取走即清） */
static char s_claim_code[KE_CLAIM_CODE_LEN];
static volatile bool s_claim_pending;

/* ---------------------------------------------------------------- 帮助 */

static void cmd_help(void)
{
	BK_LOGI(TAG, "用法：\r\n");
	BK_LOGI(TAG, "  kinecho show                     看当前配置\r\n");
	BK_LOGI(TAG, "  kinecho cfgdump                  十六进制打印内存/flash 配置（诊断 CRC 用）\r\n");
	BK_LOGI(TAG, "  kinecho host <域名|IP> [端口]     服务端地址，端口默认 80\r\n");
	BK_LOGI(TAG, "  kinecho fallback <IP> | clear     DNS 失败时的兜底 IP\r\n");
	BK_LOGI(TAG, "  kinecho wifi <ssid> <password>   Wi-Fi\r\n");
	BK_LOGI(TAG, "  kinecho device <名字>             设备名（配对时上报）\r\n");
	BK_LOGI(TAG, "  kinecho tls on|off               https\r\n");
	BK_LOGI(TAG, "  kinecho ca clear|<PEM>           服务器根证书（https 用）\r\n");
	BK_LOGI(TAG, "  kinecho claim <配对码>            换设备令牌（App 里拿）\r\n");
	BK_LOGI(TAG, "  kinecho volume <0-100>           播放音量\r\n");
	BK_LOGI(TAG, "  kinecho led <0-100>              灯亮度\r\n");
	BK_LOGI(TAG, "  kinecho log <0-4>                日志等级（0 关 / 4 debug）\r\n");
	BK_LOGI(TAG, "  kinecho reset                    清空配置，回落编译期默认值\r\n");
}

static void report_save(bool ok)
{
	BK_LOGI(TAG, "%s\r\n", ok ? "已保存到 easyflash" : "保存失败（配置只在内存里生效）");
}

/* ---------------------------------------------------------------- 命令 */

static void cli_kinecho(char *pcWriteBuffer, int xWriteBufferLen, int argc, char **argv)
{
	(void)pcWriteBuffer;
	(void)xWriteBufferLen;

	if (argc < 2) {
		cmd_help();
		return;
	}

	const char *sub = argv[1];

	if (!os_strcmp(sub, "show")) {
		ke_config_log();
		return;
	}

	if (!os_strcmp(sub, "cfgdump")) {
		ke_config_dump();
		return;
	}

	if (!os_strcmp(sub, "host")) {
		if (argc < 3) {
			BK_LOGI(TAG, "缺参数：kinecho host <域名|IP> [端口]\r\n");
			return;
		}
		int port = (argc >= 4) ? atoi(argv[3]) : 80;
		if (!ke_config_set_host(argv[2], port)) {
			BK_LOGI(TAG, "地址/端口不合法（地址最长 %d 字节，端口 1-65535）\r\n",
			        KE_CFG_HOST_LEN - 1);
			return;
		}
		report_save(ke_config_save());
		ke_config_log();
		return;
	}

	if (!os_strcmp(sub, "fallback")) {
		if (argc < 3) {
			BK_LOGI(TAG, "缺参数：kinecho fallback <IP> | clear\r\n");
			return;
		}
		if (!os_strcmp(argv[2], "clear")) {
			ke_config_set_fallback_ip("");
		} else {
			ip_addr_t ip;
			if (!ipaddr_aton(argv[2], &ip)) {
				BK_LOGI(TAG, "不是合法 IPv4：%s\r\n", argv[2]);
				return;
			}
			ke_config_set_fallback_ip(argv[2]);
		}
		report_save(ke_config_save());
		ke_config_log();
		return;
	}

	if (!os_strcmp(sub, "wifi")) {
		if (argc < 3) {
			BK_LOGI(TAG, "缺参数：kinecho wifi <ssid> [password]\r\n");
			return;
		}
		const char *pass = (argc >= 4) ? argv[3] : "";
		if (!ke_config_set_wifi(argv[2], pass)) {
			BK_LOGI(TAG, "ssid 太长（最长 %d 字节）\r\n", KE_CFG_SSID_LEN - 1);
			return;
		}
		report_save(ke_config_save());
		ke_config_log();
		BK_LOGI(TAG, "Wi-Fi 改动要重启才生效（或用 claims 后的下一次重连）\r\n");
		return;
	}

	if (!os_strcmp(sub, "device")) {
		if (argc < 3) {
			BK_LOGI(TAG, "缺参数：kinecho device <名字>\r\n");
			return;
		}
		if (!ke_config_set_device(argv[2])) {
			BK_LOGI(TAG, "设备名不合法（最长 %d 字节）\r\n", KE_CFG_DEV_LEN - 1);
			return;
		}
		report_save(ke_config_save());
		ke_config_log();
		return;
	}

	if (!os_strcmp(sub, "tls")) {
		if (argc < 3 || (os_strcmp(argv[2], "on") && os_strcmp(argv[2], "off"))) {
			BK_LOGI(TAG, "用法：kinecho tls on|off\r\n");
			return;
		}
		bool on = !os_strcmp(argv[2], "on");
		ke_config_set_tls(on);
		report_save(ke_config_save());
		BK_LOGI(TAG, "信任锚：%s\r\n", ke_config_ca_is_private() ? "私有根证书" : "内置公网根");
		return;
	}

	if (!os_strcmp(sub, "ca")) {
		if (argc < 3) {
			BK_LOGI(TAG, "用法：kinecho ca clear   或   kinecho ca <PEM 文件的完整内容>\r\n");
			BK_LOGI(TAG, "（串口一行太长的话，用配网页上传更省事）\r\n");
			return;
		}
		if (!os_strcmp(argv[2], "clear")) {
			ke_config_clear_ca();
			return;
		}
		if (ke_config_set_ca(argv[2])) {
			BK_LOGI(TAG, "根证书已保存\r\n");
		} else {
			BK_LOGI(TAG, "根证书保存失败：不是 PEM 或太长（上限 %d 字节）\r\n", KE_CA_MAX);
		}
		return;
	}

	if (!os_strcmp(sub, "claim")) {
		if (argc < 3) {
			BK_LOGI(TAG, "缺参数：kinecho claim <配对码>\r\n");
			return;
		}
		int len = os_strlen(argv[2]);
		if (len == 0 || len >= KE_CLAIM_CODE_LEN) {
			BK_LOGI(TAG, "配对码长度不对（%d）\r\n", len);
			return;
		}
		os_memcpy(s_claim_code, argv[2], len + 1);
		s_claim_pending = true;
		BK_LOGI(TAG, "已排队配对请求：%s（结果看下面的日志）\r\n", s_claim_code);
		return;
	}

	if (!os_strcmp(sub, "volume")) {
		if (argc < 3) {
			BK_LOGI(TAG, "用法：kinecho volume <0-100>（当前 %d）\r\n", ke_config_volume());
			return;
		}
		int pct = atoi(argv[2]);
		if (!ke_config_set_volume(pct)) {
			BK_LOGI(TAG, "只能是 0-100\r\n");
			return;
		}
		ke_audio_set_volume(pct);
		report_save(ke_config_save());
		return;
	}

	if (!os_strcmp(sub, "led")) {
		if (argc < 3) {
			BK_LOGI(TAG, "用法：kinecho led <0-100>（当前 %d）\r\n", ke_config_led());
			return;
		}
		int pct = atoi(argv[2]);
		if (!ke_config_set_led(pct)) {
			BK_LOGI(TAG, "只能是 0-100\r\n");
			return;
		}
		ke_led_set_brightness(pct);
		report_save(ke_config_save());
		return;
	}

	if (!os_strcmp(sub, "log")) {
		if (argc < 3) {
			BK_LOGI(TAG, "用法：kinecho log <0-4>（当前 %s）\r\n",
			        ke_log_level_name(ke_log_level()));
			return;
		}
		ke_log_set_level(atoi(argv[2]));
		return;
	}

	if (!os_strcmp(sub, "reset")) {
		ke_config_reset();
		ke_config_save();
		BK_LOGI(TAG, "已恢复编译期默认值（设备需要重新 claim）\r\n");
		ke_config_log();
		return;
	}

	BK_LOGI(TAG, "不认识的子命令：%s\r\n", sub);
	cmd_help();
}

/* ---------------------------------------------------------------- 注册 */

#define KE_CLI_CMD_CNT (sizeof(s_kinecho_commands) / sizeof(struct cli_command))
static const struct cli_command s_kinecho_commands[] = {
	{ "kinecho", "kinecho {show|cfgdump|host|fallback|wifi|device|tls|claim|volume|led|log|reset}", cli_kinecho },
};

void ke_cli_init(void)
{
	int rc = cli_register_commands(s_kinecho_commands, KE_CLI_CMD_CNT);
	BK_LOGI(TAG, "注册 kinecho 命令：%d（输入 `kinecho` 看用法）\r\n", rc);
}

/* ---------------------------------------------------------------- 队列 */

const char *ke_cli_take_claim_code(void)
{
	if (!s_claim_pending) {
		return NULL;
	}
	s_claim_pending = false;
	return s_claim_code;
}

bool ke_cli_claim_pending(void)
{
	return s_claim_pending;
}
