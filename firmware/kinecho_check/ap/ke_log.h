// SPDX-License-Identifier: Apache-2.0
/*
 * 日志：串口 + 蓝牙双出口，等级可调。
 *
 * 为什么要把日志发到手机
 * ------------------------------------------------------------------
 * 这台设备没有屏幕，配 Wi-Fi、配对、连服务器失败时，原因只写在串口上。
 * 用户手上没有串口线，只有手机。所以蓝牙配置模式里顺手把日志流带出去：
 * App 能实时看到设备在干什么，出问题不用拆机。
 *
 * 语义
 * ------------------------------------------------------------------
 *   - `KE_LOG()` 现在是 INFO 级，过滤在 ke_log_printf() 里；
 *   - 等级存在 easyflash（key `kelog`），掉电不丢；App 可随时改；
 *   - 蓝牙日志是**尽力而为**：环形缓冲 2 KB，满了丢最旧的，不阻塞业务；
 *   - 关掉日志（OFF）连串口一起静音，省得刷屏。
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

typedef enum {
	KE_LOG_OFF = 0,
	KE_LOG_ERROR = 1,
	KE_LOG_WARN = 2,
	KE_LOG_INFO = 3,
	KE_LOG_DEBUG = 4,
} ke_log_level_t;

/* 从 easyflash 读等级；不调也能工作（默认 INFO） */
void ke_log_init(void);

/* 改等级并落盘（0-4，越界返回 false） */
bool ke_log_set_level(int level);
int  ke_log_level(void);
const char *ke_log_level_name(int level);

/* 格式化一行日志：串口 + 环形缓冲。多任务可调用。 */
void ke_log_printf(int level, const char *fmt, ...);

/*
 * 取走环形缓冲里的字节（给蓝牙发送用）。
 * 返回实际取到的字节数；0 = 暂时没有。可能截断在一行中间，调用方只管发。
 */
int ke_log_take(char *out, int cap);
