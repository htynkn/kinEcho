// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <os/str.h>

#include "kinecho_config.h"
#include "ke_config.h"
#include "ke_net.h"
#include "ke_api.h"

#define TAG "KE-API"

/* 16 条消息 × 约 340 字节 JSON，留一倍余量；请求里另外用 limit 压住上限 */
#define KE_INBOX_BUF   4096
#define KE_RESP_BUF    320
#define KE_INBOX_LIMIT 8

/* ---------------------------------------------------------------- JSON */

/* 找 "key" 后的值起点（跳过空白和冒号） */
static const char *json_value(const char *obj, const char *key)
{
	char pat[32];
	os_snprintf(pat, sizeof(pat), "\"%s\"", key);
	const char *p = os_strstr(obj, pat);
	if (!p) {
		return NULL;
	}
	p += os_strlen(pat);
	while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r' || *p == ':') {
		p++;
	}
	return p;
}

static int json_int(const char *obj, const char *key, int def)
{
	const char *p = json_value(obj, key);
	if (!p) {
		return def;
	}
	int v = 0;
	while (*p >= '0' && *p <= '9') {
		v = v * 10 + (*p - '0');
		p++;
	}
	return v;
}

/* 取字符串值（带引号的那种），成功返回 true */
static bool json_str(const char *obj, const char *key, char *out, int cap)
{
	const char *p = json_value(obj, key);
	if (!p || *p != '"') {
		return false;
	}
	p++;
	int n = 0;
	while (*p && *p != '"' && n < cap - 1) {
		out[n++] = *p++;
	}
	out[n] = '\0';
	return n > 0;
}

static const char *device_id(void)
{
	return ke_config()->device;
}

/* ---------------------------------------------------------------- 配对 */

int ke_api_claim(const char *code, char *out_token, int cap)
{
	char body[192];
	int n = os_snprintf(body, sizeof(body),
	                    "{\"code\":\"%s\",\"device\":\"%s\",\"info\":\"kinecho-fw\"}",
	                    code, device_id());
	if (n <= 0 || n >= (int)sizeof(body)) {
		KE_LOG("配对码/设备名太长\r\n");
		return -1;
	}

	uint8_t resp[KE_RESP_BUF];
	int rn = ke_http_post("/api/v1/devices/claim", "application/json",
	                      (const uint8_t *)body, n, resp, sizeof(resp) - 1, 15000);
	if (rn < 0) {
		KE_LOG("配对请求失败：%d（HTTP %d）\r\n", rn, ke_http_last_status());
		return rn;
	}
	resp[rn] = '\0';

	if (ke_http_last_status() != 201) {
		KE_LOG("配对被拒：HTTP %d %s\r\n", ke_http_last_status(), (char *)resp);
		return -1;
	}
	if (!json_str((const char *)resp, "token", out_token, cap)) {
		KE_LOG("配对响应里没有 token：%s\r\n", (char *)resp);
		return -1;
	}
	KE_LOG("配对成功，已拿到设备令牌\r\n");
	return 0;
}

/* ---------------------------------------------------------------- 上传 */

int ke_api_upload(const uint8_t *wav, int len, int *out_id)
{
	char path[96];
	os_snprintf(path, sizeof(path), "/api/v1/device/%s/messages", device_id());

	uint8_t resp[KE_RESP_BUF];
	int n = ke_http_post(path, "audio/wav", wav, len, resp, sizeof(resp) - 1, 20000);
	if (n < 0) {
		KE_LOG("上传失败：%d（HTTP %d）\r\n", n, ke_http_last_status());
		return n;
	}
	resp[n] = '\0';
	if (ke_http_last_status() != 201) {
		KE_LOG("上传被拒：HTTP %d %s\r\n", ke_http_last_status(), (char *)resp);
		return -1;
	}
	if (out_id) {
		*out_id = json_int((const char *)resp, "id", 0);
	}
	KE_LOG("上传成功 %d 字节\r\n", len);
	return 0;
}

/* ---------------------------------------------------------------- 收件箱 */

int ke_api_inbox(int after, int wait_s, ke_msg_t *out, int max, int *cursor,
                 int (*abort_cb)(void))
{
	static uint8_t buf[KE_INBOX_BUF];
	char path[160];
	os_snprintf(path, sizeof(path),
	            "/api/v1/device/%s/inbox?wait=%d&after=%d&limit=%d",
	            device_id(), wait_s, after, KE_INBOX_LIMIT);

	int n = ke_http_get(path, buf, sizeof(buf) - 1, abort_cb, (uint32_t)wait_s * 1000 + 8000);
	if (n == KE_HTTP_ABORTED) {
		return KE_HTTP_ABORTED;
	}
	if (n < 0) {
		KE_LOG("inbox 读取失败：%d（HTTP %d）\r\n", n, ke_http_last_status());
		return n;
	}
	if (ke_http_last_status() != 200) {
		KE_LOG("inbox HTTP %d\r\n", ke_http_last_status());
		return -1;
	}
	buf[n] = '\0';

	const char *json = (const char *)buf;
	const char *arr = json_value(json, "messages");
	if (!arr || *arr != '[') {
		return -1;
	}
	if (cursor) {
		*cursor = json_int(json, "cursor", after);
	}

	int count = 0;
	const char *p = arr + 1;
	while (count < max) {
		const char *obj = os_strchr(p, '{');
		const char *end = os_strchr(p, ']');
		if (!obj || (end && obj > end)) {
			break;
		}
		const char *close = os_strchr(obj, '}');
		if (!close) {
			break;
		}
		char one[512];
		int len = (int)(close - obj + 1);
		if (len >= (int)sizeof(one)) {
			len = (int)sizeof(one) - 1;
		}
		os_memcpy(one, obj, len);
		one[len] = '\0';

		out[count].id = json_int(one, "id", 0);
		out[count].duration_ms = json_int(one, "duration_ms", 0);
		out[count].size = json_int(one, "size", 0);
		if (out[count].id > 0) {
			count++;
		}
		p = close + 1;
	}
	return count;
}

/* ---------------------------------------------------------------- 下载 */

int ke_api_download(int id, uint8_t *buf, int cap, int (*abort_cb)(void))
{
	char path[128];
	os_snprintf(path, sizeof(path), "/api/v1/device/%s/messages/%d/audio", device_id(), id);

	int n = ke_http_get(path, buf, cap, abort_cb, 30000);
	if (n == KE_HTTP_ABORTED) {
		return n;
	}
	if (n < 0) {
		KE_LOG("下载 #%d 失败：%d\r\n", id, n);
		return n;
	}
	if (ke_http_last_status() == 404) {
		return KE_API_NOT_FOUND;
	}
	if (ke_http_last_status() != 200) {
		KE_LOG("下载 #%d HTTP %d\r\n", id, ke_http_last_status());
		return -1;
	}
	return n;
}

/* ---------------------------------------------------------------- 最新一条 */

int ke_api_latest_id(void)
{
	char path[96];
	os_snprintf(path, sizeof(path), "/api/v1/device/%s/latest", device_id());

	uint8_t buf[KE_RESP_BUF];
	int n = ke_http_get(path, buf, sizeof(buf) - 1, NULL, 8000);
	if (n <= 0 || ke_http_last_status() != 200) {
		return 0;
	}
	buf[n] = '\0';
	return json_int((const char *)buf, "id", 0);
}

/* ---------------------------------------------------------------- 回执 */

int ke_api_ack(int id)
{
	char path[128];
	os_snprintf(path, sizeof(path), "/api/v1/device/%s/messages/%d/played", device_id(), id);

	uint8_t resp[KE_RESP_BUF];
	int n = ke_http_post(path, "application/json", (const uint8_t *)"{}", 2,
	                     resp, sizeof(resp) - 1, 8000);
	if (n < 0) {
		KE_LOG("回报已播 #%d 失败：%d\r\n", id, n);
		return n;
	}
	KE_LOG("#%d 已回报已播\r\n", id);
	return 0;
}
