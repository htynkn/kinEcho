// SPDX-License-Identifier: Apache-2.0
/*
 * 蓝牙配置模式（无屏设备的"设置界面"）
 *
 * 触发：同时按住两个键 ≥ KE_SETUP_HOLD_MS（录音中也可以，会放弃这段录音）。
 * 过程：
 *   1. 起 BLE 从机（广播名 KinEcho，服务 0xFE00），LED 琥珀三闪 + 提示音
 *   2. 手机 App 连上后：读 INFO 看当前配置、读 STATE 看状态、订阅 LOG 看日志
 *   3. App 依次写 Wi-Fi / 服务端地址 / 配对码 / 音量 / 灯亮度，最后写 APPLY
 *   4. 这里负责：改配置 → 连 Wi-Fi → /devices/claim 拿令牌 → 存 easyflash
 *      每一步的状态和失败原因都通过 STATE 通知 + RESULT 文本回给 App
 *   5. 成功后停 5 秒（让 App 读完结果）退出；超时或按任意键也能退出
 *
 * 失败**整体回滚**：这是无屏设备，留下半套配置（新 Wi-Fi + 旧令牌）时
 * 用户没法从设备上看出来，只能拆机烧录。
 *
 * 为什么不再开热点：手机配网时要切走 Wi-Fi、手动记 192.168.188.1、
 * 还得在浏览器里填表；蓝牙不需要手机离开原来的网络，也能顺手把日志带出来。
 */
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <os/str.h>
#include <stdlib.h>

#include "kinecho_config.h"
#include "ke_config.h"
#include "ke_net.h"
#include "ke_api.h"
#include "ke_audio.h"
#include "ke_keys.h"
#include "ke_led.h"
#include "ke_log.h"
#include "ke_ble.h"
#include "ke_setup.h"

#define TAG "KE-SETUP"

#define KE_SETUP_TIMEOUT_MS   (5 * 60 * 1000)   /* 配置模式最长 5 分钟 */
#define KE_SETUP_OK_DWELL_MS  5000              /* 成功后留 5 秒让 App 读完结果 */
#define KE_SETUP_WIFI_WAIT_MS 20000

/* App 暂存区：APPLY 之前只改内存，不写 flash */
static char s_ssid[KE_CFG_SSID_LEN];
static char s_pass[KE_CFG_PASS_LEN];
static char s_url[96];
static char s_code[16];
static bool s_have_wifi;
static bool s_have_url;
static bool s_have_code;

/* ---------------------------------------------------------------- 地址 */

/* 把 "http://host:port" / "https://host" 拆开 */
static bool parse_url(const char *url, bool *tls, char *host, int cap, int *port)
{
	const char *p = url;
	*tls = false;

	if (!os_strncasecmp(p, "http://", 7)) {
		p += 7;
	} else if (!os_strncasecmp(p, "https://", 8)) {
		p += 8;
		*tls = true;
	} else {
		return false;
	}

	char tmp[96];
	int n = os_strlen(p);
	if (n == 0 || n >= (int)sizeof(tmp)) {
		return false;
	}
	os_memcpy(tmp, p, n + 1);
	tmp[n] = '\0';

	char *slash = os_strchr(tmp, '/');
	if (slash) {
		*slash = '\0';
	}

	int pt = *tls ? 443 : 80;
	char *colon = os_strchr(tmp, ':');
	if (colon) {
		*colon = '\0';
		pt = atoi(colon + 1);
	}
	if (!tmp[0] || (int)os_strlen(tmp) >= cap || pt <= 0 || pt > 65535) {
		return false;
	}
	os_strcpy(host, tmp);
	*port = pt;
	return true;
}

/* ---------------------------------------------------------------- 单条命令 */

static void stage_defaults(void)
{
	const ke_cfg_t *c = ke_config();
	os_strcpy(s_ssid, c->ssid);
	os_strcpy(s_pass, c->pass);
	os_snprintf(s_url, sizeof(s_url), "%s://%s:%u",
	            c->tls ? "https" : "http", c->host, (unsigned)c->port);
	s_code[0] = '\0';
	s_have_wifi = false;
	s_have_url = false;
	s_have_code = false;
}

/* 返回 0 = 成功；<0 = 失败（已写好 RESULT 并通知过 App） */
static int apply(void)
{
	bool tls = false;
	char host[KE_CFG_HOST_LEN];
	int port = 0;

	if (s_have_url || !ke_config()->host[0]) {
		if (!parse_url(s_url, &tls, host, sizeof(host), &port)) {
			ke_ble_set_result("服务端地址格式不对，应该像 https://你的域名 或 http://192.168.1.10:8000");
			ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_BAD_ARG);
			return -1;
		}
	}
	if ((s_have_wifi && !s_ssid[0]) || (!s_have_wifi && !ke_config()->ssid[0])) {
		ke_ble_set_result("Wi-Fi 名称不能为空");
		ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_BAD_ARG);
		return -1;
	}

	/* 先备份：任何一步失败都整体回滚，不留半套配置 */
	ke_cfg_t backup;
	ke_config_snapshot(&backup);

	if (s_have_wifi) {
		ke_config_set_wifi(s_ssid, s_pass);
	}
	if (s_have_url) {
		ke_config_set_host(host, port);
		ke_config_set_tls(tls);
	}

	ke_ble_set_result("正在连接 Wi-Fi…");
	ke_ble_state(KE_BLE_ST_CONNECTING, KE_BLE_ERR_NONE);
	ke_net_wifi_reconfigure();
	if (!ke_net_wifi_connect(KE_SETUP_WIFI_WAIT_MS)) {
		ke_config_restore(&backup);
		ke_net_wifi_reconfigure();
		ke_ble_set_result("连不上 Wi-Fi「%s」：名称或密码不对，也可能是 5GHz 信号太弱",
		                  ke_config()->ssid);
		ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_WIFI);
		return -1;
	}
	ke_ble_state(KE_BLE_ST_WIFI_OK, KE_BLE_ERR_NONE);

	if (s_have_code) {
		ke_ble_set_result("Wi-Fi 已连上，正在向服务器配对…");
		ke_ble_state(KE_BLE_ST_CLAIMING, KE_BLE_ERR_NONE);

		char token[KE_CFG_TOK_LEN];
		if (ke_api_claim(s_code, token, sizeof(token)) != 0) {
			ke_config_restore(&backup);
			ke_net_wifi_reconfigure();
			ke_ble_set_result("配对失败：配对码过期/用过，或服务端地址不对（%s:%d）",
			                  ke_config()->host, (unsigned)ke_config()->port);
			ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_CLAIM);
			return -1;
		}
		ke_config_set_token(token);
	} else if (!ke_config_claimed()) {
		ke_config_restore(&backup);
		ke_net_wifi_reconfigure();
		ke_ble_set_result("还没配对：请在 App 里填服务端给的配对码");
		ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_NO_CODE);
		return -1;
	}

	if (!ke_config_save()) {
		ke_ble_set_result("配置写不进 flash，请检查分区表");
		ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_SAVE);
		return -1;
	}

	ke_ble_set_result("配置已保存，设备已就绪");
	ke_ble_state(KE_BLE_ST_DONE, KE_BLE_ERR_NONE);
	return 0;
}

/* 处理一条手机下发的命令；返回 true 表示已经 APPLY 成功 */
static bool handle_req(const ke_ble_req_t *req)
{
	bool ok = false;

	switch (req->op) {
	case KE_BLE_OP_SET_WIFI: {
		if (!req->ssid[0] || os_strlen(req->ssid) >= sizeof(s_ssid)
		    || os_strlen(req->pass) >= sizeof(s_pass)) {
			ke_ble_set_result("Wi-Fi 名称太长或为空");
			ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_BAD_ARG);
			break;
		}
		/* 只放暂存区：APPLY 之前不碰配置，避免留下"半套配置" */
		os_strcpy(s_ssid, req->ssid);
		os_strcpy(s_pass, req->pass);
		s_have_wifi = true;
		ke_ble_set_result("Wi-Fi 已收到：%s", s_ssid);
		ke_ble_state(KE_BLE_ST_IDLE, KE_BLE_ERR_NONE);
		break;
	}
	case KE_BLE_OP_SET_SERVER: {
		bool tls = false;
		char host[KE_CFG_HOST_LEN];
		int port = 0;
		if (!parse_url(req->url, &tls, host, sizeof(host), &port)) {
			ke_ble_set_result("服务端地址格式不对，应该像 https://你的域名");
			ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_BAD_ARG);
			break;
		}
		os_strcpy(s_url, req->url);
		s_have_url = true;
		ke_ble_set_result("服务端已收到：%s", s_url);
		ke_ble_state(KE_BLE_ST_IDLE, KE_BLE_ERR_NONE);
		break;
	}
	case KE_BLE_OP_SET_CODE: {
		os_strcpy(s_code, req->code);
		s_have_code = true;
		ke_ble_set_result("配对码已收到");
		ke_ble_state(KE_BLE_ST_IDLE, KE_BLE_ERR_NONE);
		break;
	}
	case KE_BLE_OP_SET_VOLUME: {
		if (!ke_config_set_volume(req->value)) {
			ke_ble_set_result("音量只能是 0-100");
			ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_BAD_ARG);
			break;
		}
		ke_audio_set_volume(req->value);
		ke_config_save();
		ke_ble_set_result("音量 %d%%", req->value);
		ke_ble_state(KE_BLE_ST_IDLE, KE_BLE_ERR_NONE);
		break;
	}
	case KE_BLE_OP_SET_LED: {
		if (!ke_config_set_led(req->value)) {
			ke_ble_set_result("灯亮度只能是 0-100");
			ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_BAD_ARG);
			break;
		}
		ke_led_set_brightness(req->value);
		ke_config_save();
		ke_ble_set_result("灯亮度 %d%%", req->value);
		ke_ble_state(KE_BLE_ST_IDLE, KE_BLE_ERR_NONE);
		break;
	}
	case KE_BLE_OP_SET_LOG: {
		if (!ke_log_set_level(req->value)) {
			ke_ble_set_result("日志等级只能是 0-4");
			ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_BAD_ARG);
			break;
		}
		ke_ble_set_result("日志等级：%s", ke_log_level_name(req->value));
		ke_ble_state(KE_BLE_ST_IDLE, KE_BLE_ERR_NONE);
		break;
	}
	case KE_BLE_OP_APPLY:
		ok = (apply() == 0);
		break;
	case KE_BLE_OP_GET: {
		ke_ble_set_result("Wi-Fi %s / 音量 %d%% / 灯 %d%% / 日志 %s",
		                  ke_config()->ssid[0] ? ke_config()->ssid : "(未设置)",
		                  ke_config_volume(), ke_config_led(),
		                  ke_log_level_name(ke_log_level()));
		ke_ble_state(KE_BLE_ST_IDLE, KE_BLE_ERR_NONE);
		break;
	}
	case KE_BLE_OP_CLEAR: {
		ke_config_reset();
		ke_config_save();
		ke_audio_set_volume(ke_config_volume());
		ke_led_set_brightness(ke_config_led());
		stage_defaults();
		ke_net_wifi_reconfigure();
		ke_ble_set_result("已清空配置，设备回到未配对状态");
		ke_ble_state(KE_BLE_ST_CLEARED, KE_BLE_ERR_NONE);
		break;
	}
	case KE_BLE_OP_REBOOT:
		ke_ble_set_result("设备正在重启…");
		ke_ble_state(KE_BLE_ST_IDLE, KE_BLE_ERR_NONE);
		rtos_delay_milliseconds(200);
		bk_reboot();
		break;
	default:
		ke_ble_set_result("不认识的命令 0x%02x", req->op);
		ke_ble_state(KE_BLE_ST_ERROR, KE_BLE_ERR_BAD_ARG);
		break;
	}
	return ok;
}

/* ---------------------------------------------------------------- 主流程 */

int ke_setup_run(void)
{
	KE_LOG("进入蓝牙配置模式（%d 秒内不配就自动退出）\r\n",
	       KE_SETUP_TIMEOUT_MS / 1000);
	ke_led_set_state(KE_LED_SETUP);
	ke_audio_beep(KE_BEEP_NEW);

	stage_defaults();

	if (!ke_ble_config_start()) {
		KE_LOG("蓝牙配置起不来\r\n");
		ke_led_set_state(KE_LED_OFF);
		return -1;
	}

	uint32_t start = rtos_get_time();
	uint32_t ok_at = 0;
	int result = 1;
	bool keys_armed = false;

	while (1) {
		ke_ble_req_t req;
		if (ke_ble_take_req(&req)) {
			if (handle_req(&req)) {
				KE_LOG("蓝牙配置完成，%d 秒后退出配置模式\r\n", KE_SETUP_OK_DWELL_MS / 1000);
				ke_audio_beep(KE_BEEP_OK);
				ok_at = rtos_get_time();
				result = 0;
			}
			continue;
		}

		if (result == 0 && rtos_get_time() - ok_at > KE_SETUP_OK_DWELL_MS) {
			break;
		}
		if (rtos_get_time() - start > KE_SETUP_TIMEOUT_MS) {
			KE_LOG("蓝牙配置超时\r\n");
			break;
		}

		/* 按键退出：进配置时用户正按着两个键，所以先等它们都松开再认按键 */
		if (!ke_key_raw_down(KE_KEY_1) && !ke_key_raw_down(KE_KEY_2)) {
			keys_armed = true;
		} else if (keys_armed) {
			KE_LOG("按键取消蓝牙配置\r\n");
			break;
		}

		rtos_delay_milliseconds(100);
	}

	ke_ble_config_stop();
	ke_led_set_state(KE_LED_OFF);
	return result;
}
