// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <os/str.h>
#include <stdlib.h>

#include <modules/wifi.h>
#include <components/netif.h>

#include "kinecho_config.h"
#include "ke_config.h"
#include "ke_net.h"
#include "ke_api.h"
#include "ke_audio.h"
#include "ke_keys.h"
#include "ke_led.h"
#include "ke_web.h"
#include "ke_setup.h"

#define TAG "KE-SETUP"

#define KE_AP_SSID            "KinEcho-Setup"
#define KE_AP_IP              "192.168.188.1"   /* 与 SDK 内置 DHCP 的网段保持一致 */
#define KE_AP_MASK            "255.255.255.0"

#define KE_SETUP_TIMEOUT_MS   (5 * 60 * 1000)   /* 配网模式最长 5 分钟 */
#define KE_SETUP_OK_DWELL_MS  8000              /* 成功后留 8 秒让页面显示结果 */
#define KE_SETUP_APPLY_GRACE  400               /* 让 /save 的响应先发出去，再抢射频 */
#define KE_SETUP_WIFI_WAIT_MS 20000

/*
 * lwip 在 AP 起来时会把默认 netif 切成 AP（port/net.c: ap_set_default_netif），
 * 之后所有**外发**流量都从热点接口出去，claim 就永远发不到服务器。
 * 这个函数在 SDK 里没有头文件声明，但符号是全局的。
 */
extern void sta_set_default_netif(void);

/* ---------------------------------------------------------------- softap */

static bool softap_start(void)
{
	netif_ip4_config_t ip4 = {0};
	os_strcpy(ip4.ip, KE_AP_IP);
	os_strcpy(ip4.mask, KE_AP_MASK);
	os_strcpy(ip4.gateway, KE_AP_IP);
	os_strcpy(ip4.dns, KE_AP_IP);
	bk_err_t rc = bk_netif_set_ip4_config(NETIF_IF_AP, &ip4);
	if (rc != BK_OK) {
		KE_LOG("设 AP IP 失败：%d\r\n", rc);
	}

	wifi_ap_config_t ap = WIFI_DEFAULT_AP_CONFIG();
	os_strcpy(ap.ssid, KE_AP_SSID);
	ap.password[0] = '\0';
	ap.security = WIFI_SECURITY_NONE;   /* 开放网络：手机不用输密码就能连 */
	ap.channel = 0;                     /* 0 = 自动选信道（随后随 STA 信道一起走） */
	ap.max_con = 2;
	ap.hidden = 0;

	rc = bk_wifi_ap_set_config(&ap);
	if (rc != BK_OK) {
		KE_LOG("ap_set_config 失败：%d\r\n", rc);
		return false;
	}
	rc = bk_wifi_ap_start();
	if (rc != BK_OK) {
		KE_LOG("ap_start 失败：%d\r\n", rc);
		return false;
	}

	netif_ip4_config_t now = {0};
	if (bk_netif_get_ip4_config(NETIF_IF_AP, &now) == BK_OK) {
		KE_LOG("配网热点已开：SSID=%s  地址=http://%s/\r\n", KE_AP_SSID, now.ip);
	} else {
		KE_LOG("配网热点已开：SSID=%s  地址=http://%s/\r\n", KE_AP_SSID, KE_AP_IP);
	}
	return true;
}

static void softap_stop(void)
{
	bk_wifi_ap_stop();
	/* AP 停了要把默认出口拉回 STA，否则后面的录音上传/长轮询会发不出去 */
	sta_set_default_netif();
	KE_LOG("配网热点已关\r\n");
}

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

/* ---------------------------------------------------------------- 应用 */

static int apply_form(const ke_form_t *f, const char *ca_pem, char *err, int cap)
{
	bool tls = false;
	char host[KE_CFG_HOST_LEN];
	int port = 0;

	if (!parse_url(f->url, &tls, host, sizeof(host), &port)) {
		os_snprintf(err, cap, "服务端地址格式不对，应该像 https://你的域名 或 http://192.168.1.10:8000");
		return -1;
	}
	if (!f->ssid[0]) {
		os_snprintf(err, cap, "Wi-Fi 名称不能为空");
		return -1;
	}

	/* 根证书要先落盘：紧接着的 TLS 握手就要用它。
	 * 上传了就是"私有 CA 模式"，之后不再信任公网根。 */
	if (ca_pem) {
		if (!ke_config_set_ca(ca_pem)) {
			os_snprintf(err, cap, "根证书保存失败（不是 PEM 或太长）");
			return -1;
		}
	}

	/* 先备份：任何一步失败都整体回滚，不留半套配置 */
	ke_cfg_t backup;
	ke_config_snapshot(&backup);

	ke_config_set_wifi(f->ssid, f->pass);
	ke_config_set_host(host, port);
	ke_config_set_tls(tls);

	ke_net_wifi_reconfigure();
	ke_web_set_state(KE_SETUP_CONNECTING, "正在连接 Wi-Fi…");
	if (!ke_net_wifi_connect(KE_SETUP_WIFI_WAIT_MS)) {
		ke_config_restore(&backup);
		os_snprintf(err, cap, "连不上 Wi-Fi「%s」：名称或密码不对，也可能是 5GHz 信号太弱", f->ssid);
		return -1;
	}

	ke_web_set_state(KE_SETUP_CONNECTING, "Wi-Fi 已连上，正在向服务器配对…");

	/* AP 还在时默认出口是热点，必须先切回 STA 再发请求 */
	sta_set_default_netif();

	char token[KE_CFG_TOK_LEN];
	if (ke_api_claim(f->code, token, sizeof(token)) != 0) {
		ke_config_restore(&backup);
		os_snprintf(err, cap, "配对失败：配对码过期/用过，或服务端地址不对（%s:%d）", host, port);
		return -1;
	}

	ke_config_set_token(token);
	if (!ke_config_save()) {
		os_snprintf(err, cap, "配对成功但配置写不进 flash，请检查分区表");
		return -1;
	}
	return 0;
}

/* ---------------------------------------------------------------- 主流程 */

int ke_setup_run(void)
{
	KE_LOG("进入配网模式（%d 秒内不配就自动退出）\r\n", KE_SETUP_TIMEOUT_MS / 1000);
	ke_led_set_state(KE_LED_SETUP);
	ke_audio_beep(KE_BEEP_NEW);

	if (!softap_start()) {
		KE_LOG("配网起不来：softap 失败\r\n");
		return -1;
	}
	ke_web_start();

	uint32_t start = rtos_get_time();
	uint32_t ok_at = 0;
	int result = 1;
	bool keys_armed = false;

	while (1) {
		ke_form_t form;
		if (ke_web_take_form(&form)) {
			/* 先把表单拿到手再改 Wi-Fi：连 STA 会切射频信道，
			 * 浏览器那条连接很可能断掉，所以 /save 的响应必须已经写完。 */
			rtos_delay_milliseconds(KE_SETUP_APPLY_GRACE);

			const char *ca_pem = ke_web_take_ca();
			char err[96];
			if (apply_form(&form, ca_pem, err, sizeof(err)) == 0) {
				KE_LOG("配对成功，8 秒后退出配网模式\r\n");
				ke_web_set_state(KE_SETUP_OK, "配对成功");
				ke_audio_beep(KE_BEEP_OK);
				ok_at = rtos_get_time();
				result = 0;
			} else {
				KE_LOG("配网失败：%s\r\n", err);
				ke_web_set_state(KE_SETUP_ERROR, err);
				ke_audio_beep(KE_BEEP_ERR);
			}
			continue;
		}

		if (result == 0 && rtos_get_time() - ok_at > KE_SETUP_OK_DWELL_MS) {
			break;
		}
		if (rtos_get_time() - start > KE_SETUP_TIMEOUT_MS) {
			KE_LOG("配网超时\r\n");
			break;
		}

		/* 按键退出：进配网时用户正按着两个键，所以先等它们都松开再认按键 */
		if (!ke_key_raw_down(KE_KEY_1) && !ke_key_raw_down(KE_KEY_2)) {
			keys_armed = true;
		} else if (keys_armed) {
			KE_LOG("按键取消配网\r\n");
			break;
		}

		rtos_delay_milliseconds(100);
	}

	ke_web_stop();
	softap_stop();
	ke_led_set_state(KE_LED_OFF);
	return result;
}
