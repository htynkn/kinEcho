// SPDX-License-Identifier: Apache-2.0
/*
 * 串口配网/调试命令（115200，命令前缀 `kinecho`）
 *
 * ★ 串口上要先发 `ap_cmd`：UART 上挂着的是 CP（Wi-Fi 核）的 shell，
 *   它只把 `ap_cmd <命令>` 转给 AP。所以终端里要敲：
 *
 *       ap_cmd kinecho show
 *       ap_cmd kinecho wifi MyWiFi mypassword
 *
 *   （tools/cmd.py 会自动补这个前缀，直接 `cmd.py "kinecho show"` 就行。）
 *
 *     kinecho show                       看当前配置（令牌只打前 6 位）
 *     kinecho cfgdump                    十六进制打内存/flash 配置，诊断"掉配置"用
 *     kinecho host <域名|IP> [端口]       服务端地址；端口默认 80
 *     kinecho fallback <IP> | clear      DNS 失败时的兜底 IP
 *     kinecho wifi <ssid> <password>     Wi-Fi
 *     kinecho device <名字>               设备名（配对时上报）
 *     kinecho tls on|off                 https 开关（私网 http 调试可以不开）
 *     kinecho claim <配对码>              用家长网页上的一次性码换设备令牌
 *     kinecho reset                      清空配置，回落编译期默认值
 *
 * 为什么 claim 不在这里直接发网络请求
 * ------------------------------------------------------------------
 * 网络（socket、s_last_status、Wi-Fi 状态机）都归 app_task 顺序使用，
 * CLI 在另一个任务里。为了不引入锁，`claim` 只把配对码排进队列，
 * 由 app_task 在下一个循环里执行——它同时会把正在挂着的长轮询打断，
 * 所以从敲命令到出结果通常只要几十毫秒。
 */
#pragma once

#include <stdbool.h>

/* 注册 `kinecho` 命令；必须在 bk_init() 之后调用 */
void ke_cli_init(void);

/* app_task 每次循环调用：有配对请求就返回配对码（并清空），否则 NULL */
const char *ke_cli_take_claim_code(void);

/* 有未处理的配对请求（用来让长轮询提前返回） */
bool ke_cli_claim_pending(void);
