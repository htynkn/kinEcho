// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <os/str.h>
#include <stdlib.h>

#include "lwip/sockets.h"

#include "kinecho_config.h"
#include "ke_config.h"
#include "ke_web.h"

#define TAG "KE-WEB"

#define KE_WEB_PORT        80
#define KE_WEB_TASK_STACK  4096
#define KE_REQ_BUF         1024
#define KE_BODY_BUF        4096   /* 要装得下 URL 编码后的根证书 PEM */

/* ---------------------------------------------------------------- 状态 */

static volatile bool s_running;
static int s_listen_fd = -1;
static beken_thread_t s_task = NULL;

/* 表单：web 任务写、setup 任务读。同一时刻只有一个连接在处理，所以
 * 一个 volatile 标志 + 单向交接就够了（写的人先填数据再置标志）。 */
static ke_form_t s_form;
static volatile bool s_form_ready;

/* 浏览器上传的根证书（可选）：单独放，不塞进 ke_form_t，
 * 免得一个 3 KB 的结构体在任务栈上来回复制。 */
static char s_ca_pem[KE_CA_MAX + 1];
static volatile bool s_ca_ready;

static volatile ke_setup_state_t s_state = KE_SETUP_IDLE;
static char s_state_msg[96];

/* ---------------------------------------------------------------- 响应 */

static int send_all(int fd, const void *data, int len)
{
	const uint8_t *p = (const uint8_t *)data;
	int sent = 0;
	int retry = 0;
	while (sent < len) {
		int n = send(fd, p + sent, len - sent, 0);
		if (n > 0) {
			sent += n;
			retry = 0;
		} else if (++retry > 20) {
			return -1;
		} else {
			rtos_delay_milliseconds(10);
		}
	}
	return 0;
}

static void send_response(int fd, int code, const char *ctype,
                          const char *body, int body_len, const char *extra)
{
	char hdr[320];
	int n = os_snprintf(hdr, sizeof(hdr),
	                    "HTTP/1.1 %d %s\r\n"
	                    "Content-Type: %s\r\n"
	                    "Content-Length: %d\r\n"
	                    "Cache-Control: no-store\r\n"
	                    "Connection: close\r\n"
	                    "%s"
	                    "\r\n",
	                    code,
	                    code == 200 ? "OK" : code == 202 ? "Accepted" :
	                    code == 302 ? "Found" : "Bad Request",
	                    ctype, body_len, extra ? extra : "");
	if (n <= 0 || n >= (int)sizeof(hdr)) {
		return;
	}
	if (send_all(fd, hdr, n) == 0 && body && body_len > 0) {
		send_all(fd, body, body_len);
	}
}

static void send_redirect(int fd, const char *to)
{
	char extra[96];
	os_snprintf(extra, sizeof(extra), "Location: %s\r\n", to);
	/* 手机做 captive 探测时，302 到门口页面是最通用的做法 */
	send_response(fd, 302, "text/plain; charset=utf-8", "", 0, extra);
}

/* ---------------------------------------------------------------- 页面 */

static const char s_page[] =
"<!doctype html><html lang=zh-CN><head><meta charset=utf-8>"
"<meta name=viewport content='width=device-width,initial-scale=1'>"
"<title>小伴音盒 · 配网</title><style>"
"*{box-sizing:border-box}body{margin:0;padding:22px 18px 40px;background:#f4f1ea;color:#2c2a26;"
"font:16px/1.5 -apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif}"
"h1{font-size:20px;margin:0 0 4px}.sub{margin:0 0 20px;color:#8a857c;font-size:13px}"
"label{display:block;margin:0 0 14px;font-size:13px;color:#8a857c}"
"input{display:block;width:100%;margin-top:6px;padding:12px 14px;font:inherit;font-size:16px;"
"border:1px solid #e6e0d4;border-radius:12px;background:#fffdf8;color:#2c2a26}"
"input:focus{outline:2px solid #4a7fd4;outline-offset:1px}"
"button{width:100%;padding:14px;font:inherit;font-size:16px;font-weight:600;color:#fff;"
"border:0;border-radius:14px;background:#d4694a;margin-top:6px}"
"button:disabled{opacity:.5}"
".st{margin-top:18px;padding:14px;border-radius:12px;font-size:14px;background:#fffdf8;"
"border:1px solid #e6e0d4;color:#8a857c;min-height:1em}"
".st.ok{color:#2f7d4a;border-color:#bfe0cb;background:#f2faf5}"
".st.err{color:#b4402a;border-color:#f0c8bc;background:#fdf3ef}"
".tip{margin-top:16px;font-size:12px;color:#8a857c}"
"code{background:#ece7df;padding:1px 5px;border-radius:4px}"
"</style></head><body>"
"<h1>小伴音盒</h1>"
"<p class=sub>配好之后，这台盒子就能和家里的手机互发语音留言。</p>"
"<form id=f>"
"<label>Wi-Fi 名称<input name=ssid required autocapitalize=off autocomplete=off placeholder='家里路由器的名字'></label>"
"<label>Wi-Fi 密码<input name=pass type=password autocomplete=off placeholder='没有密码就留空'></label>"
"<label>服务端地址<input name=url required autocapitalize=off autocomplete=off placeholder='http://192.168.1.10:8000'></label>"
"<label>配对码<input name=code required autocapitalize=characters autocomplete=off placeholder='ABCD-EFGH'></label>"
"<label>服务器根证书（可选，PEM）<input type=file id=cafile accept='.pem,.crt,text/plain'>"
"<span style='display:block;margin-top:4px'>服务端用自建 CA（Caddy <code>tls internal</code>）就传根证书；"
"用 Let's Encrypt 的话已经内置，不用传。</span></label>"
"<button id=b>连接并配对</button>"
"</form>"
"<div class=st id=s>填好上面的四项，点按钮开始。</div>"
"<p class=tip>配对码在手机网页「添加设备」里生成，10 分钟内有效、只能用一次。"
"<br>地址填 <code>https://你的域名</code>（推荐）或 <code>http://服务器IP:8000</code>。</p>"
"<script>"
"var f=document.getElementById('f'),s=document.getElementById('s'),b=document.getElementById('b'),"
"ca=document.getElementById('cafile');"
"function show(c,t){s.className='st '+c;s.textContent=t;}"
"function poll(t0){fetch('/status',{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){"
"if(j.state==='ok'){show('ok','配对成功！盒子马上进入待机，拿起来就能用了。');b.disabled=false;}"
"else if(j.state==='error'){show('err','失败：'+j.msg);b.disabled=false;}"
"else if(Date.now()-t0<30000){setTimeout(function(){poll(t0);},800);}"
"else{show('err','超时了。检查服务端地址和配对码后重试。');b.disabled=false;}"
"}).catch(function(){if(Date.now()-t0<30000){setTimeout(function(){poll(t0);},1200);}"
"else{show('err','连不上盒子了，重新点一次。');b.disabled=false;}});}"
"f.addEventListener('submit',function(e){e.preventDefault();b.disabled=true;"
"show('','正在保存…');"
"var fd=new FormData(f);"
"var readCa=ca.files[0]?ca.files[0].text():Promise.resolve(null);"
"readCa.then(function(txt){if(txt){if(txt.indexOf('BEGIN CERTIFICATE')<0){"
"show('err','那个文件看起来不是 PEM 证书');b.disabled=false;return null;}fd.append('ca',txt);}"
"return fetch('/save',{method:'POST',body:new URLSearchParams(fd)});}).then(function(r){"
"if(!r)return;if(!r.ok)throw new Error('HTTP '+r.status);"
"show('','正在连 Wi-Fi 并配对，最多等 25 秒…（Wi-Fi 可能会闪断一下）');poll(Date.now());"
"}).catch(function(err){show('err','提交失败：'+err.message);b.disabled=false;});});"
"</script></body></html>";

/* ---------------------------------------------------------------- 表单 */

static int hex_val(char c)
{
	if (c >= '0' && c <= '9') return c - '0';
	if (c >= 'a' && c <= 'f') return c - 'a' + 10;
	if (c >= 'A' && c <= 'F') return c - 'A' + 10;
	return -1;
}

/* application/x-www-form-urlencoded：name=va%20lue&... */
static void url_decode(const char *src, int src_len, char *dst, int cap)
{
	int w = 0;
	for (int i = 0; i < src_len && w < cap - 1; i++) {
		char c = src[i];
		if (c == '+') {
			dst[w++] = ' ';
		} else if (c == '%' && i + 2 < src_len) {
			int hi = hex_val(src[i + 1]);
			int lo = hex_val(src[i + 2]);
			if (hi >= 0 && lo >= 0) {
				dst[w++] = (char)((hi << 4) | lo);
				i += 2;
			} else {
				dst[w++] = c;
			}
		} else {
			dst[w++] = c;
		}
	}
	dst[w] = '\0';
}

/* 取一个字段；返回是否找到 */
static bool form_field(const char *body, const char *name, char *out, int cap)
{
	int name_len = os_strlen(name);
	const char *p = body;

	while (p && *p) {
		const char *amp = os_strchr(p, '&');
		int seg_len = amp ? (int)(amp - p) : (int)os_strlen(p);

		if (seg_len > name_len && !os_strncmp(p, name, name_len) && p[name_len] == '=') {
			url_decode(p + name_len + 1, seg_len - name_len - 1, out, cap);
			return true;
		}
		p = amp ? amp + 1 : NULL;
	}
	out[0] = '\0';
	return false;
}

/* ---------------------------------------------------------------- 请求 */

static int read_until_headers(int fd, char *buf, int cap, int *have)
{
	int n = 0;
	int retry = 0;

	while (n < cap - 1) {
		int got = recv(fd, buf + n, cap - 1 - n, 0);
		if (got > 0) {
			n += got;
			buf[n] = '\0';
			retry = 0;
			if (os_strstr(buf, "\r\n\r\n")) {
				*have = n;
				return 0;
			}
		} else if (++retry > 30) {
			break;
		}
	}
	*have = n;
	return n > 0 ? 0 : -1;
}

/* 在请求头里找某个字段（不区分大小写），返回值起点 */
static const char *http_field(const char *hdr, const char *name)
{
	int name_len = os_strlen(name);
	const char *p = hdr;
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

/*
 * 按 Content-Length 把 body 读全。
 * 不能假设 body 跟请求头一起到：浏览器常把它们拆成两个 TCP 段，
 * 只读一次就解析会出现“偶发 400 缺字段”。
 */
static int read_body(int fd, const char *partial, int partial_len,
                     char *out, int cap, const char *hdr)
{
	int want = 0;
	const char *cl = http_field(hdr, "Content-Length");
	if (cl) {
		want = atoi(cl);
	}
	if (want < 0) {
		want = 0;
	}
	if (want > cap - 1) {
		return -1;                /* 表单不可能这么大，直接拒 */
	}

	int n = partial_len < want ? partial_len : want;
	os_memcpy(out, partial, n);

	int retry = 0;
	while (n < want) {
		int got = recv(fd, out + n, want - n, 0);
		if (got > 0) {
			n += got;
			retry = 0;
		} else if (++retry > 30) {
			break;
		}
	}
	out[n] = '\0';
	return n;
}

static void handle_client(int fd)
{
	static char req[KE_REQ_BUF + 1];
	static char body[KE_BODY_BUF + 1];
	int have = 0;

	if (read_until_headers(fd, req, KE_REQ_BUF, &have) != 0) {
		return;
	}
	req[have] = '\0';

	const char *hdr_end = os_strstr(req, "\r\n\r\n");
	if (!hdr_end) {
		send_response(fd, 400, "text/plain; charset=utf-8", "bad request", 11, NULL);
		return;
	}
	const char *body_start = hdr_end + 4;
	int partial_len = have - (int)(body_start - req);
	if (partial_len < 0) {
		partial_len = 0;
	}

	/* 请求行：METHOD SP PATH SP HTTP/1.1 */
	char method[8] = {0};
	char path[96] = {0};
	if (sscanf(req, "%7s %95s", method, path) != 2) {
		send_response(fd, 400, "text/plain; charset=utf-8", "bad request", 11, NULL);
		return;
	}

	KE_LOG("HTTP %s %s\r\n", method, path);

	if (!os_strcmp(method, "GET") && (!os_strcmp(path, "/") || !os_strcmp(path, "/index.html"))) {
		send_response(fd, 200, "text/html; charset=utf-8",
		              s_page, (int)os_strlen(s_page), NULL);
		return;
	}

	if (!os_strcmp(method, "GET") && !os_strcmp(path, "/status")) {
		char json[192];
		const char *st = "idle";
		if (s_state == KE_SETUP_CONNECTING) st = "connecting";
		else if (s_state == KE_SETUP_OK) st = "ok";
		else if (s_state == KE_SETUP_ERROR) st = "error";
		int n = os_snprintf(json, sizeof(json), "{\"state\":\"%s\",\"msg\":\"%s\"}",
		                    st, s_state_msg);
		if (n > 0 && n < (int)sizeof(json)) {
			send_response(fd, 200, "application/json; charset=utf-8", json, n, NULL);
		}
		return;
	}

	if (!os_strcmp(method, "POST") && !os_strcmp(path, "/save")) {
		int len = read_body(fd, body_start, partial_len, body, sizeof(body), req);
		if (len < 0) {
			const char *msg = "表单太大了";
			send_response(fd, 400, "text/plain; charset=utf-8", msg, (int)os_strlen(msg), NULL);
			return;
		}

		ke_form_t f;
		os_memset(&f, 0, sizeof(f));
		bool ok = form_field(body, "ssid", f.ssid, sizeof(f.ssid)) && f.ssid[0];
		ok = ok && form_field(body, "url", f.url, sizeof(f.url)) && f.url[0];
		ok = ok && form_field(body, "code", f.code, sizeof(f.code)) && f.code[0];
		form_field(body, "pass", f.pass, sizeof(f.pass));

		/* 根证书是可选的：有就用它（私有 CA 模式），没有就用内置公网根 */
		s_ca_ready = false;
		s_ca_pem[0] = '\0';
		if (form_field(body, "ca", s_ca_pem, sizeof(s_ca_pem)) && s_ca_pem[0]) {
			if (!os_strstr(s_ca_pem, "-----BEGIN CERTIFICATE-----")) {
				const char *msg = "上传的根证书不是 PEM（应该以 -----BEGIN CERTIFICATE----- 开头）";
				send_response(fd, 400, "text/plain; charset=utf-8", msg,
				              (int)os_strlen(msg), NULL);
				return;
			}
			s_ca_ready = true;
		}

		if (!ok) {
			const char *msg = "缺字段：Wi-Fi 名称 / 服务端地址 / 配对码 都必须填";
			send_response(fd, 400, "text/plain; charset=utf-8", msg, (int)os_strlen(msg), NULL);
			return;
		}

		/* 交给 ke_setup：连 AP 时信道会切，这条连接很可能被打断，
		 * 所以先把表单交出去，再立刻把响应写回浏览器。 */
		os_memcpy(&s_form, &f, sizeof(f));
		s_state = KE_SETUP_CONNECTING;
		os_snprintf(s_state_msg, sizeof(s_state_msg), "正在连接…");
		s_form_ready = true;

		const char *msg = "{\"ok\":true}";
		send_response(fd, 202, "application/json; charset=utf-8", msg, (int)os_strlen(msg), NULL);
		return;
	}

	/* 其它任何路径（手机 captive 探测会请求一堆奇怪域名）→ 回门口页面 */
	send_redirect(fd, "/");
}

/* ---------------------------------------------------------------- 主循环 */

static void web_task(void *arg)
{
	(void)arg;

	s_listen_fd = socket(AF_INET, SOCK_STREAM, 0);
	if (s_listen_fd < 0) {
		KE_LOG("socket() 失败\r\n");
		s_running = false;
		return;
	}

	int on = 1;
	setsockopt(s_listen_fd, SOL_SOCKET, SO_REUSEADDR, &on, sizeof(on));

	struct sockaddr_in addr;
	os_memset(&addr, 0, sizeof(addr));
	addr.sin_family = AF_INET;
	addr.sin_addr.s_addr = INADDR_ANY;
	addr.sin_port = htons(KE_WEB_PORT);

	if (bind(s_listen_fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
		KE_LOG("bind :%d 失败\r\n", KE_WEB_PORT);
		closesocket(s_listen_fd);
		s_listen_fd = -1;
		s_running = false;
		return;
	}
	if (listen(s_listen_fd, 2) < 0) {
		KE_LOG("listen 失败\r\n");
		closesocket(s_listen_fd);
		s_listen_fd = -1;
		s_running = false;
		return;
	}

	KE_LOG("配网页已启动：http://<AP IP>/  （监听 %d）\r\n", KE_WEB_PORT);

	while (s_running) {
		fd_set rset;
		struct timeval tv = { .tv_sec = 0, .tv_usec = 200000 };
		FD_ZERO(&rset);
		FD_SET(s_listen_fd, &rset);

		int n = select(s_listen_fd + 1, &rset, NULL, NULL, &tv);
		if (n <= 0 || !FD_ISSET(s_listen_fd, &rset)) {
			continue;
		}

		struct sockaddr_in peer;
		socklen_t plen = sizeof(peer);
		int fd = accept(s_listen_fd, (struct sockaddr *)&peer, &plen);
		if (fd < 0) {
			continue;
		}

		struct timeval rtv = { .tv_sec = 2, .tv_usec = 0 };
		setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &rtv, sizeof(rtv));
		struct timeval stv = { .tv_sec = 2, .tv_usec = 0 };
		setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &stv, sizeof(stv));

		handle_client(fd);
		closesocket(fd);
	}

	if (s_listen_fd >= 0) {
		closesocket(s_listen_fd);
		s_listen_fd = -1;
	}
	KE_LOG("配网页已停止\r\n");
}

/* ---------------------------------------------------------------- 对外 */

void ke_web_start(void)
{
	if (s_running) {
		return;
	}
	s_form_ready = false;
	s_state = KE_SETUP_IDLE;
	s_state_msg[0] = '\0';
	s_running = true;

	int rc = rtos_create_thread(&s_task, BEKEN_DEFAULT_WORKER_PRIORITY, "ke_web",
	                            (beken_thread_function_t)web_task,
	                            KE_WEB_TASK_STACK, NULL);
	if (rc != 0) {
		KE_LOG("起 web 任务失败：%d\r\n", rc);
		s_running = false;
	}
}

void ke_web_stop(void)
{
	if (!s_running) {
		return;
	}
	s_running = false;
	/* 留一拍让 select 超时退出，再等任务自己收尾 */
	rtos_delay_milliseconds(400);
	s_task = NULL;
}

bool ke_web_take_form(ke_form_t *out)
{
	if (!s_form_ready) {
		return false;
	}
	os_memcpy(out, &s_form, sizeof(*out));
	s_form_ready = false;
	return true;
}

const char *ke_web_take_ca(void)
{
	if (!s_ca_ready) {
		return NULL;
	}
	s_ca_ready = false;
	return s_ca_pem;
}

void ke_web_set_state(ke_setup_state_t st, const char *msg)
{
	s_state = st;
	if (!msg) {
		s_state_msg[0] = '\0';
		return;
	}
	/* 状态文案里有用户输入（SSID），直接拼进 JSON 会把页面弄崩，
	 * 所以把双引号、反斜杠和控制字符都替掉。 */
	int w = 0;
	for (int i = 0; msg[i] && w < (int)sizeof(s_state_msg) - 1; i++) {
		unsigned char c = (unsigned char)msg[i];
		if (c == '"' || c == '\\') {
			s_state_msg[w++] = '\'';
		} else if (c < 0x20) {
			s_state_msg[w++] = ' ';
		} else {
			s_state_msg[w++] = (char)c;
		}
	}
	s_state_msg[w] = '\0';
}
