// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <os/str.h>

#include "bk_ef.h"

#include "kinecho_config.h"
#include "ke_config.h"

#define TAG     "KE-CFG"
#define CFG_KEY "kecfg"

static ke_cfg_t s_cfg;
static bool s_loaded;

/* ---------------------------------------------------------------- 工具 */

static uint32_t crc32_calc(const uint8_t *data, int len)
{
	uint32_t crc = 0xFFFFFFFFu;
	for (int i = 0; i < len; i++) {
		crc ^= data[i];
		for (int b = 0; b < 8; b++) {
			crc = (crc >> 1) ^ (0xEDB88320u & (uint32_t)(-(int32_t)(crc & 1)));
		}
	}
	return ~crc;
}

/* 把 crc 字段当 0 参与计算，避免"算出来的值写进去又对不上" */
static uint32_t cfg_crc(const ke_cfg_t *c)
{
	ke_cfg_t tmp = *c;
	tmp.crc = 0;
	return crc32_calc((const uint8_t *)&tmp, sizeof(tmp));
}

/*
 * 字符串拷贝：保证以 '\0' 结尾，返回 false 表示被截断。
 * 所有 setter 都走这里，避免手写 memcpy 忘掉结尾。
 */
static bool copy_str(char *dst, int cap, const char *src)
{
	if (!src) {
		dst[0] = '\0';
		return true;
	}
	int n = os_strlen(src);
	if (n >= cap) {
		os_memcpy(dst, src, cap - 1);
		dst[cap - 1] = '\0';
		return false;
	}
	os_memcpy(dst, src, n + 1);
	return true;
}

static void cfg_fill_defaults(ke_cfg_t *c)
{
	os_memset(c, 0, sizeof(*c));
	c->magic = KE_CFG_MAGIC;
	c->version = KE_CFG_VERSION;
	copy_str(c->host, sizeof(c->host), KE_SERVER_HOST);
	/* KE_SERVER_FALLBACK_IP 允许是空字符串 */
	copy_str(c->fallback_ip, sizeof(c->fallback_ip), KE_SERVER_FALLBACK_IP);
	c->port = KE_SERVER_PORT;
	c->tls = KE_SERVER_TLS ? 1 : 0;
	copy_str(c->device, sizeof(c->device), KE_DEVICE_ID);
	copy_str(c->token, sizeof(c->token), KE_TOKEN);
	copy_str(c->ssid, sizeof(c->ssid), KE_WIFI_SSID);
	copy_str(c->pass, sizeof(c->pass), KE_WIFI_PASSWORD);
	c->crc = cfg_crc(c);
}

/* ---------------------------------------------------------------- 读取 */

void ke_config_init(void)
{
	if (s_loaded) {
		return;
	}
	s_loaded = true;

	ke_cfg_t from_flash;
	os_memset(&from_flash, 0, sizeof(from_flash));

	int n = bk_get_env_enhance(CFG_KEY, &from_flash, sizeof(from_flash));

	if (n <= 0) {
		cfg_fill_defaults(&s_cfg);
		KE_LOG("配置：easyflash 里没有记录，用编译期默认值\r\n");
		ke_config_log();
		return;
	}

	/* 长度不对 / magic / 版本 / crc 任何一项不过，都整体回落默认值：
	 * 半个配置比没有配置更难查（表现为"地址对但令牌是旧的"这种玄学问题）。 */
	uint32_t crc = cfg_crc(&from_flash);
	const char *why = NULL;

	if (n != (int)sizeof(from_flash)) {
		why = "长度变了（固件结构改过）";
	} else if (from_flash.magic != KE_CFG_MAGIC) {
		why = "magic 不对";
	} else if (from_flash.version != KE_CFG_VERSION) {
		why = "版本不认识";
	} else if (crc != from_flash.crc) {
		why = "crc 校验失败";
	}

	if (why) {
		KE_LOG("配置：%s（flash 里 %d 字节），回落默认值\r\n", why, n);
		cfg_fill_defaults(&s_cfg);
		ke_config_log();
		return;
	}

	s_cfg = from_flash;
	KE_LOG("配置：已从 easyflash 读取 %d 字节\r\n", n);
	ke_config_log();
}

const ke_cfg_t *ke_config(void)
{
	if (!s_loaded) {
		ke_config_init();
	}
	return &s_cfg;
}

/* ---------------------------------------------------------------- 写入 */

bool ke_config_save(void)
{
	s_cfg.magic = KE_CFG_MAGIC;
	s_cfg.version = KE_CFG_VERSION;
	s_cfg.crc = cfg_crc(&s_cfg);

	EfErrCode rc = bk_set_env_enhance(CFG_KEY, &s_cfg, sizeof(s_cfg));
	if (rc != EF_NO_ERR) {
		KE_LOG("配置：写入 easyflash 失败 rc=%d\r\n", rc);
		return false;
	}
	KE_LOG("配置：已保存 %d 字节\r\n", (int)sizeof(s_cfg));
	return true;
}

void ke_config_reset(void)
{
	/* 先恢复内存，再尽力把 flash 里的记录删掉。
	 * easyflash 的删除失败不应该阻止设备回到"可配网"状态。 */
	cfg_fill_defaults(&s_cfg);
	EfErrCode rc = bk_set_env(CFG_KEY, NULL);
	if (rc != EF_NO_ERR) {
		KE_LOG("配置：删除 flash 记录失败 rc=%d（内存已恢复默认值）\r\n", rc);
	}
}

bool ke_config_claimed(void)
{
	return ke_config()->token[0] != '\0';
}

void ke_config_snapshot(ke_cfg_t *out)
{
	*out = s_cfg;
}

void ke_config_restore(const ke_cfg_t *in)
{
	/* 只恢复内存副本，不碰 flash：调用方确认好用之后才 save */
	s_cfg = *in;
}

/* ---------------------------------------------------------------- setter */

bool ke_config_set_host(const char *host, int port)
{
	if (!host || !host[0] || port <= 0 || port > 65535) {
		return false;
	}
	if (!copy_str(s_cfg.host, sizeof(s_cfg.host), host)) {
		return false;
	}
	s_cfg.port = (uint16_t)port;
	return true;
}

bool ke_config_set_fallback_ip(const char *ip)
{
	/* 允许填空字符串 = 关掉兜底 IP；是不是合法 IPv4 交给 ke_net 的 ipaddr_aton 判 */
	return copy_str(s_cfg.fallback_ip, sizeof(s_cfg.fallback_ip), ip ? ip : "");
}

bool ke_config_set_device(const char *id)
{
	if (!id || !id[0] || os_strlen(id) > 64) {
		return false;
	}
	return copy_str(s_cfg.device, sizeof(s_cfg.device), id);
}

bool ke_config_set_wifi(const char *ssid, const char *pass)
{
	if (!ssid || !ssid[0]) {
		return false;
	}
	if (!copy_str(s_cfg.ssid, sizeof(s_cfg.ssid), ssid)) {
		return false;
	}
	return copy_str(s_cfg.pass, sizeof(s_cfg.pass), pass ? pass : "");
}

bool ke_config_set_tls(bool on)
{
	s_cfg.tls = on ? 1 : 0;
	return true;
}

bool ke_config_set_token(const char *token)
{
	return copy_str(s_cfg.token, sizeof(s_cfg.token), token ? token : "");
}

/* ---------------------------------------------------------------- 打印 */

void ke_config_log(void)
{
	char tok[8] = "";
	if (s_cfg.token[0]) {
		/* 只打前 6 位：够核对"是不是这一串"，又不至于把凭据完整写进日志 */
		os_snprintf(tok, sizeof(tok), "%.6s…", s_cfg.token);
	}
	KE_LOG("配置：server=%s:%u%s fallback=%s device=%s wifi=%s token=%s\r\n",
	       s_cfg.host[0] ? s_cfg.host : "(空)",
	       (unsigned)s_cfg.port,
	       s_cfg.tls ? "(https)" : "(http)",
	       s_cfg.fallback_ip[0] ? s_cfg.fallback_ip : "-",
	       s_cfg.device[0] ? s_cfg.device : "(空)",
	       s_cfg.ssid[0] ? s_cfg.ssid : "(空)",
	       tok[0] ? tok : "(未配对)");
}
