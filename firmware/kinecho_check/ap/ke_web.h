// SPDX-License-Identifier: Apache-2.0
/*
 * 配网用的迷你 HTTP 服务器（只在配网模式下跑，监听 80）。
 *
 * 为什么要自己写：本 SDK 的 AP 侧只有 http 客户端（utils_httpc），没有 server。
 * 而这里只需要三个路由，自己写反而能精确控制内存和超时。
 *
 * 路由：
 *   GET  /        配网页面（内联 CSS/JS，不依赖外网）
 *   POST /save    提交表单（Wi-Fi + 服务端地址 + 配对码），立刻回 202
 *   GET  /status  页面轮询连接/配对结果
 *   其它          302 到 /（手机做 captive 探测时会打到各种乱七八糟的域名）
 *
 * 设计要点：
 *   - 表单不在这里"用掉"：只排队交给 ke_setup，由它做连网 + claim。
 *     因为连 AP 跟连 STA 抢同一个射频，信道切换会让这条 HTTP 连接断掉，
 *     所以必须先把响应写回去，让页面靠轮询拿结果。
 *   - 同一时刻只处理一个连接（配网场景只有一台手机），不为并发写代码。
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

/* 浏览器提交的四个字段 */
typedef struct {
	char ssid[33];
	char pass[65];
	char url[96];      /* http://host:port 或 https://host:port */
	char code[16];     /* 一次性配对码 */
} ke_form_t;

/* 配网进度：页面通过 GET /status 读 */
typedef enum {
	KE_SETUP_IDLE = 0,
	KE_SETUP_CONNECTING,
	KE_SETUP_OK,
	KE_SETUP_ERROR,
} ke_setup_state_t;

/* 起/停服务器（ke_setup 负责调用，自己不要单独起） */
void ke_web_start(void);
void ke_web_stop(void);

/* ke_setup 循环里调用：有浏览器提交的表单就取走并返回 true */
bool ke_web_take_form(ke_form_t *out);

/*
 * 取走浏览器上传的根证书 PEM；没有就返回 NULL。
 * 返回的指针指向内部静态缓冲，下次提交表单前一直有效 —— 不复制是因为
 * PEM 有 1~2 KB，而这个任务只有 4 KB 栈。
 */
const char *ke_web_take_ca(void);

/* ke_setup 回报进度，页面轮询时读到 */
void ke_web_set_state(ke_setup_state_t st, const char *msg);
