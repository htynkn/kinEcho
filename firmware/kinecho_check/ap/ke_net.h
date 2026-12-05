// SPDX-License-Identifier: Apache-2.0
/*
 * 网络层：Wi-Fi STA + 一个够用就好的 HTTP/1.1 客户端（lwip BSD socket）
 *
 * 为什么不用 SDK 的 httpc：这里只有 4 个固定请求，自己写能精确控制
 * 超时、body 大小和"按键要把请求打断"这件事，代码量反而更小。
 *
 * 约定：所有请求都带 Connection: close，服务端回完就关连接，
 * 因此不用处理 keep-alive 和 pipelining。
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

/* 连 Wi-Fi 并等 DHCP 拿到 IP；返回 true 表示在线 */
bool ke_net_wifi_connect(uint32_t timeout_ms);

/* 当前是否已经拿到 IP（掉线会变 false） */
bool ke_net_wifi_online(void);

/* 故意断开重连，用于出错后自愈 */
void ke_net_wifi_restart(void);

/*
 * Wi-Fi 凭据被改过之后调用：断开并把状态机复位，
 * 下一次 ke_net_wifi_connect() 才会用 ke_config() 里的新值重新 set_config。
 */
void ke_net_wifi_reconfigure(void);

/*
 * 发一个 GET/POST，把响应体读进 buf。
 *
 * abort_cb：每收一小段就回调一次，返回 true 时立刻放弃请求并返回 KE_HTTP_ABORTED，
 *           用来让"按住 KEY1"能马上打断正在等待的长轮询。
 * timeout_ms：整次请求（含等待响应）的上限。
 *
 * 返回值：
 *   >=0            响应体长度
 *   KE_HTTP_ABORTED 被 abort_cb 打断
 *   KE_HTTP_TOOBIG 响应体超过 cap
 *   其他负数        套接字/解析错误
 */
#define KE_HTTP_ABORTED   (-10)
#define KE_HTTP_TOOBIG    (-11)

int ke_http_get(const char *path, uint8_t *buf, int cap,
                int (*abort_cb)(void), uint32_t timeout_ms);

int ke_http_post(const char *path, const char *content_type,
                 const uint8_t *body, int body_len,
                 uint8_t *resp, int resp_cap, uint32_t timeout_ms);

/* 最近一次响应的 HTTP 状态码（200/201/…），失败时为 0 */
int ke_http_last_status(void);
