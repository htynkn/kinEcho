// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <os/str.h>
#include <stdlib.h>
#include <errno.h>
#include <modules/wifi.h>
#include <components/netif.h>

#include "lwip/sockets.h"
#include "lwip/netdb.h"
#include "lwip/ip_addr.h"
#include "lwip/api.h"

#include "kinecho_config.h"
#include "ke_config.h"
#include "ke_net.h"
#include "ke_tls.h"

#define TAG "KE-NET"

#define KE_RECV_SLICE_MS   25      /* 每 25 ms 醒一次，顺便检查按键是否要打断 */
#define KE_CONNECT_TIMEOUT 5000

static int s_last_status = 0;
static bool s_wifi_started = false;

/* ---------------------------------------------------------------- 工具 */

static uint32_t ms_now(void)
{
	return rtos_get_time();
}

/* ---------------------------------------------------------------- Wi-Fi */

static bool ip_ready(void)
{
	wifi_link_status_t st;
	if (bk_wifi_sta_get_link_status(&st) != BK_OK) {
		return false;
	}
	return st.state == WIFI_LINKSTATE_STA_GOT_IP;
}

bool ke_net_wifi_connect(uint32_t timeout_ms)
{
	if (ip_ready()) {
		return true;
	}

	const ke_cfg_t *cfg = ke_config();
	if (!cfg->ssid[0]) {
		KE_LOG("没配 Wi-Fi：串口执行 `kinecho wifi <ssid> <password>`\r\n");
		return false;
	}

	wifi_sta_config_t sta = {0};
	os_strcpy(sta.ssid, cfg->ssid);
	os_strcpy(sta.password, cfg->pass);

	KE_LOG("连接 Wi-Fi \"%s\" …\r\n", cfg->ssid);
	if (!s_wifi_started) {
		bk_err_t r1 = bk_wifi_sta_set_config(&sta);
		bk_err_t r2 = bk_wifi_sta_start();
		KE_LOG("sta_set_config=%d sta_start=%d\r\n", r1, r2);
		s_wifi_started = true;
	} else {
		bk_wifi_sta_connect();
	}

	uint32_t waited = 0;
	while (waited < timeout_ms) {
		if (ip_ready()) {
			/* 链路状态先到、netif 地址后同步，这里多等几拍再打印 */
			netif_ip4_config_t ip4 = {0};
			for (int i = 0; i < 10; i++) {
				if (bk_netif_get_ip4_config(NETIF_IF_STA, &ip4) == BK_OK
				    && ip4.ip[0] && os_strcmp(ip4.ip, "0.0.0.0") != 0) {
					break;
				}
				rtos_delay_milliseconds(100);
			}
			KE_LOG("已联网，IP=%s dns=%s 服务端=%s:%u\r\n",
			       ip4.ip, ip4.dns, cfg->host, (unsigned)cfg->port);
			return true;
		}
		rtos_delay_milliseconds(200);
		waited += 200;
	}
	KE_LOG("连 Wi-Fi 超时（%u ms）\r\n", timeout_ms);
	return false;
}

bool ke_net_wifi_online(void)
{
	return ip_ready();
}

void ke_net_wifi_restart(void)
{
	KE_LOG("重启 Wi-Fi 连接\r\n");
	bk_wifi_sta_disconnect();
	rtos_delay_milliseconds(300);
	bk_wifi_sta_connect();
}

void ke_net_wifi_reconfigure(void)
{
	/* 不复位 s_wifi_started 的话，ke_net_wifi_connect() 会继续用旧的 SSID，
	 * 配网时就会“新密码存进去了但还是连旧 Wi-Fi”。 */
	if (s_wifi_started) {
		bk_wifi_sta_disconnect();
		rtos_delay_milliseconds(300);
		s_wifi_started = false;
	}
}

/* ---------------------------------------------------------------- 解析地址 */

/*
 * 先当作 IP 字面量试，再走 DNS；DNS 失败还有配置里的兜底 IP。
 * 兜底 IP 是专门给“家里路由器 DNS 抽风 → 设备变砖（无屏，改不了）”准备的。
 */
static int resolve(struct sockaddr_in *addr)
{
	const ke_cfg_t *cfg = ke_config();

	os_memset(addr, 0, sizeof(*addr));
	addr->sin_family = AF_INET;
	addr->sin_port = htons(cfg->port);

	ip_addr_t ip;
	if (ipaddr_aton(cfg->host, &ip)) {
		addr->sin_addr.s_addr = ip_addr_get_ip4_u32(&ip);
		return 0;
	}

	if (netconn_gethostbyname(cfg->host, &ip) == ERR_OK) {
		addr->sin_addr.s_addr = ip_addr_get_ip4_u32(&ip);
		return 0;
	}

	KE_LOG("域名解析失败：%s\r\n", cfg->host);
	if (cfg->fallback_ip[0] && ipaddr_aton(cfg->fallback_ip, &ip)) {
		KE_LOG("回落到兜底 IP %s\r\n", cfg->fallback_ip);
		addr->sin_addr.s_addr = ip_addr_get_ip4_u32(&ip);
		return 0;
	}
	return -1;
}

/* ---------------------------------------------------------------- 收发 */

static int open_socket(uint32_t timeout_ms)
{
	const ke_cfg_t *cfg = ke_config();
	struct sockaddr_in addr;

	if (resolve(&addr) != 0) {
		return -1;
	}

	int s = socket(AF_INET, SOCK_STREAM, 0);
	if (s < 0) {
		KE_LOG("socket() 失败\r\n");
		return -1;
	}

	struct timeval rtv = { .tv_sec = 0, .tv_usec = KE_RECV_SLICE_MS * 1000 };
	struct timeval stv = { .tv_sec = 5, .tv_usec = 0 };
	setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &rtv, sizeof(rtv));
	setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, &stv, sizeof(stv));

	uint32_t start = ms_now();
	while (connect(s, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
		if (ms_now() - start > KE_CONNECT_TIMEOUT) {
			close(s);
			KE_LOG("连不上 %s:%u\r\n", cfg->host, (unsigned)cfg->port);
			return -1;
		}
		rtos_delay_milliseconds(100);
	}
	return s;
}

static void close_socket(int s)
{
	closesocket(s);
}

/*
 * 连接抽象：明文和 TLS 走同一套上层代码。
 * io_recv 的返回值：>0 字节、0 对端关闭、-1 这一拍没数据（超时，可重试）、
 * -2 硬错误（TLS 报错等，应尽快放弃，不要等到 deadline）。
 */
typedef struct {
	int  fd;
	bool tls;
} ke_io_t;

static int io_send(ke_io_t *io, const void *buf, int len)
{
	if (io->tls) {
		return ke_tls_send(buf, len);
	}
	int n = send(io->fd, buf, len, 0);
	if (n > 0) {
		return n;
	}
	if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
		return KE_TLS_AGAIN;
	}
	return -1;
}

static int io_recv(ke_io_t *io, void *buf, int len)
{
	if (io->tls) {
		int n = ke_tls_recv(buf, len);
		if (n > 0) {
			return n;
		}
		if (n == 0) {
			return 0;
		}
		return (n == KE_TLS_AGAIN) ? -1 : -2;
	}
	int n = recv(io->fd, buf, len, 0);
	if (n > 0) {
		return n;
	}
	if (n == 0) {
		return 0;
	}
	return -1;
}

static int send_all(ke_io_t *io, const void *data, int len)
{
	const uint8_t *p = (const uint8_t *)data;
	int sent = 0;
	int retry = 0;
	while (sent < len) {
		int n = io_send(io, p + sent, len - sent);
		if (n > 0) {
			sent += n;
			retry = 0;
		} else if (n < 0 || ++retry > 30) {
			/* 超时（SO_SNDTIMEO 5 s）重试几次就放弃；硬错误直接放弃 */
			return -1;
		} else {
			rtos_delay_milliseconds(20);
		}
	}
	return 0;
}

/*
 * 从 socket 精确读 want 字节。
 * 收不到（超时）就回去看 abort_cb/总超时，所以调用方的 timeout 可以远大于切片超时。
 */
static int read_exact(ke_io_t *io, uint8_t *dst, int want, int (*abort_cb)(void), uint32_t deadline)
{
	int got = 0;
	while (got < want) {
		int n = io_recv(io, dst + got, want - got);
		if (n > 0) {
			got += n;
			continue;
		}
		if (n == 0) {
			return got;                  /* 对端关了 */
		}
		if (n == -2) {
			return -2;                   /* TLS/网络硬错误，别在这里空转到 deadline */
		}
		if (abort_cb && abort_cb()) {
			return KE_HTTP_ABORTED;
		}
		if ((int32_t)(deadline - ms_now()) <= 0) {
			return got;                  /* 超时，返回已读到的 */
		}
	}
	return got;
}

static int read_byte(ke_io_t *io, uint8_t *out, int (*abort_cb)(void), uint32_t deadline)
{
	int n = read_exact(io, out, 1, abort_cb, deadline);
	return n == 1 ? 1 : n;   /* 0 = 对端关闭，<0 = 错误 */
}

/* 逐字节读到 "\r\n\r\n"，够本项目的响应头用（几百字节） */
static int read_headers(ke_io_t *io, char *hdr, int cap, int (*abort_cb)(void), uint32_t deadline)
{
	int n = 0;
	while (n < cap - 1) {
		int rc = read_byte(io, (uint8_t *)&hdr[n], abort_cb, deadline);
		if (rc <= 0) {
			return rc;
		}
		n++;
		if (n >= 4 && !os_memcmp(&hdr[n - 4], "\r\n\r\n", 4)) {
			hdr[n] = '\0';
			return n;
		}
	}
	return -1;
}

static const char *hdr_field(const char *hdr, const char *name)
{
	const char *p = hdr;
	int name_len = os_strlen(name);
	while ((p = os_strstr(p, "\r\n")) != NULL) {
		p += 2;
		if (!os_strncasecmp(p, name, name_len) && p[name_len] == ':') {
			p += name_len + 1;
			while (*p == ' ') {
				p++;
			}
			return p;
		}
	}
	return NULL;
}

static int read_chunked(ke_io_t *io, uint8_t *buf, int cap, int (*abort_cb)(void), uint32_t deadline)
{
	int total = 0;
	char line[16];
	while (1) {
		int n = 0;
		/* 读一行十六进制块长度 */
		while (n < (int)sizeof(line) - 1) {
			int rc = read_byte(io, (uint8_t *)&line[n], abort_cb, deadline);
			if (rc <= 0) {
				return rc < 0 ? rc : total;
			}
			if (line[n] == '\n') {
				break;
			}
			if (line[n] != '\r') {
				n++;
			}
		}
		line[n] = '\0';
		int size = 0;
		for (int i = 0; line[i]; i++) {
			char c = line[i];
			int v;
			if (c >= '0' && c <= '9') v = c - '0';
			else if (c >= 'a' && c <= 'f') v = c - 'a' + 10;
			else if (c >= 'A' && c <= 'F') v = c - 'A' + 10;
			else break;
			size = size * 16 + v;
		}
		if (size == 0) {
			return total;
		}
		if (total + size > cap) {
			return KE_HTTP_TOOBIG;
		}
		int got = read_exact(io, buf + total, size, abort_cb, deadline);
		if (got != size) {
			return got < 0 ? got : total;
		}
		total += size;
		uint8_t crlf[2];
		read_exact(io, crlf, 2, abort_cb, deadline);
	}
}

/* ---------------------------------------------------------------- 请求 */

static int do_request(ke_io_t *io, const char *method, const char *path,
                      const char *content_type,
                      const uint8_t *body, int body_len)
{
	const ke_cfg_t *cfg = ke_config();
	char hdr[720];
	int n = os_snprintf(hdr, sizeof(hdr),
	                    "%s %s HTTP/1.1\r\n"
	                    "Host: %s:%u\r\n"
	                    "X-KinEcho-Token: %s\r\n"
	                    "User-Agent: kinecho/2\r\n"
	                    "Accept: */*\r\n"
	                    "Content-Type: %s\r\n"
	                    "Content-Length: %d\r\n"
	                    "Connection: close\r\n\r\n",
	                    method, path, cfg->host, (unsigned)cfg->port,
	                    cfg->token,
	                    content_type ? content_type : "application/octet-stream",
	                    body_len);
	if (n <= 0 || n >= (int)sizeof(hdr)) {
		return -1;
	}

	if (send_all(io, hdr, os_strlen(hdr)) != 0) {
		return -1;
	}
	if (body && body_len > 0 && send_all(io, body, body_len) != 0) {
		return -1;
	}
	return 0;
}

static int request(const char *method, const char *path, const char *content_type,
                   const uint8_t *body, int body_len,
                   uint8_t *resp, int resp_cap, int (*abort_cb)(void), uint32_t timeout_ms)
{
	s_last_status = 0;
	const ke_cfg_t *cfg = ke_config();

	int fd = open_socket(timeout_ms);
	if (fd < 0) {
		return -1;
	}

	ke_io_t io = { .fd = fd, .tls = false };

	if (cfg->tls) {
		int rc = ke_tls_begin(fd, cfg->host, abort_cb, timeout_ms);
		if (rc != 0) {
			KE_LOG("TLS 握手没成功：%s\r\n", ke_tls_error(rc));
			close_socket(fd);
			return -1;
		}
		io.tls = true;
	}

	int ret = -1;
	uint32_t deadline = ms_now() + timeout_ms;

	int rc = do_request(&io, method, path, content_type, body, body_len);
	if (rc != 0) {
		KE_LOG("请求发送失败 %s\r\n", path);
		goto out;
	}

	char hdr[768];
	rc = read_headers(&io, hdr, sizeof(hdr), abort_cb, deadline);
	if (rc <= 0) {
		ret = (rc < 0) ? rc : -1;
		goto out;
	}

	const char *st = os_strstr(hdr, "HTTP/1.");
	if (st) {
		s_last_status = atoi(st + 9);
	}
	if (s_last_status >= 400) {
		KE_LOG("HTTP %d for %s\r\n", s_last_status, path);
	}

	ret = -1;
	const char *te = hdr_field(hdr, "Transfer-Encoding");
	const char *cl = hdr_field(hdr, "Content-Length");

	if (te && !os_strncasecmp(te, "chunked", 7)) {
		ret = read_chunked(&io, resp, resp_cap, abort_cb, deadline);
	} else if (cl) {
		int want = atoi(cl);
		if (want > resp_cap) {
			ret = KE_HTTP_TOOBIG;
			goto out;
		}
		if (want == 0) {
			ret = 0;
		} else {
			ret = read_exact(&io, resp, want, abort_cb, deadline);
			if (ret >= 0 && ret != want) {
				/* 超时/对端提前关闭，拿到的数据不完整，当失败处理 */
				KE_LOG("响应不完整：%d/%d\r\n", ret, want);
				ret = -2;
			}
		}
	} else {
		/* 没有长度信息：读到对端关闭为止 */
		ret = read_exact(&io, resp, resp_cap, abort_cb, deadline);
	}

out:
	if (io.tls) {
		ke_tls_end();
	}
	close_socket(fd);
	return ret;
}

int ke_http_get(const char *path, uint8_t *buf, int cap,
                int (*abort_cb)(void), uint32_t timeout_ms)
{
	return request("GET", path, NULL, NULL, 0, buf, cap, abort_cb, timeout_ms);
}

int ke_http_post(const char *path, const char *content_type,
                 const uint8_t *body, int body_len,
                 uint8_t *resp, int resp_cap, uint32_t timeout_ms)
{
	return request("POST", path, content_type, body, body_len,
	               resp, resp_cap, NULL, timeout_ms);
}

int ke_http_last_status(void)
{
	return s_last_status;
}
