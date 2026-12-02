// SPDX-License-Identifier: Apache-2.0
/*
 * TLS 客户端（mbedtls 直连，不走 SDK 的 bk_https 封装）
 *
 * 为什么不用 bk_https / ssl_read：
 *   SDK 那层在"这一拍没数据"时会打一条 BK_LOGE，而本项目的长轮询每 40 ms
 *   就要醒一次看按键，一次 20 秒的轮询会刷屏几百行错误日志。
 *   直接用 mbedtls 的 WANT_READ/WANT_WRITE，正好对上现有"切片 + abort 回调"
 *   的读取模型，一行日志都不多。
 *
 * 信任锚（两种模式，互斥）
 *   - 用户通过配网页上传过根证书 → **只用**那张（自建 CA / Caddy tls internal）
 *   - 没上传过 → 用内置的 Let's Encrypt 根（ISRG Root X1 + X2，见 ke_ca.c）
 *   互斥是有意的：否则攻击者用任何一张公网证书就能把私有 CA 部署降级掉。
 *
 * 关于证书有效期：SDK 的 mbedtls 配置里没开 MBEDTLS_HAVE_TIME（设备没有 RTC），
 * 所以**不校验证书起止时间**，安全性完全依赖"链能落到我 pin 的这个根"。
 * 对自建私有 CA 是合适的；对公网 CA 意味着过期证书仍然可用 —— 已知取舍。
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

/* 这一拍没数据（超时 / 需要重试）；调用方检查 abort 和 deadline 后继续 */
#define KE_TLS_AGAIN   (-1001)

/* 在已经 connect() 好的 socket 上做 TLS 握手。
 * 返回 0 成功；<0 失败（可用 ke_tls_error() 转成人话）。 */
int ke_tls_begin(int fd, const char *host, int (*abort_cb)(void), uint32_t timeout_ms);

/* 发送：>0 = 已发字节；KE_TLS_AGAIN = 重试；<0 其他错误 */
int ke_tls_send(const void *buf, int len);

/* 接收：>0 = 字节数；0 = 对端关闭；KE_TLS_AGAIN = 重试；<0 其他错误 */
int ke_tls_recv(void *buf, int len);

/* 关连接并释放（每次请求结束都要调，设备端刻意不做 TLS 会话复用） */
void ke_tls_end(void);

/* 错误码 -> 一句人话（日志/配网页面用） */
const char *ke_tls_error(int rc);
