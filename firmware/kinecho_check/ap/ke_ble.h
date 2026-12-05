// SPDX-License-Identifier: Apache-2.0
/*
 * 蓝牙配置（BLE 从机）：无屏设备的"设置界面"
 *
 * 为什么是蓝牙而不是热点
 * ------------------------------------------------------------------
 * 原来的配网是"开热点 + 浏览器填表"：要切 Wi-Fi、要记住 192.168.188.1、
 * 还得在手机浏览器里输配对码。改成 BLE 以后：App 一打开就能扫到设备、
 * 连上就能看状态和日志，配完直接断开，手机不用离开原来的 Wi-Fi。
 * 顺带还能改音量、灯亮度、日志等级。
 *
 * 服务结构（16 bit 自定义 UUID）
 * ------------------------------------------------------------------
 *   0xFE00  服务
 *   0xFE01  REQ     手机 → 设备：写命令帧（见 ke_ble_op_t）
 *   0xFE02  STATE   设备 → 手机：读 + 通知，2 字节 [状态, 错误码]
 *   0xFE03  INFO    读：当前配置的 JSON 文本
 *   0xFE04  RESULT  读：上一次操作的结果文本（中文，App 直接显示）
 *   0xFE05  LOG     设备 → 手机：日志流（首字节 0x01 表示日志文本）
 *
 * 并发约定
 * ------------------------------------------------------------------
 * BLE 回调跑在协议栈任务里，只做"拷贝 + 置标志"，真正改配置/连 Wi-Fi/配对
 * 由 app_task 通过 ke_ble_take_req() 取走顺序执行——和原来配网页那套一样，
 * 不给固件引入新的并发路径。日志泵单独一个低优先级任务，尽力而为。
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

/* 手机写入的命令（0xFE01 帧的第一个字节） */
typedef enum {
	KE_BLE_OP_NONE = 0,
	KE_BLE_OP_SET_WIFI = 1,      /* ssid_len ssid pass_len pass */
	KE_BLE_OP_SET_SERVER = 2,    /* "http(s)://host[:port]" 文本 */
	KE_BLE_OP_SET_CODE = 3,      /* 一次性配对码 "ABCD-EFGH" */
	KE_BLE_OP_SET_VOLUME = 4,    /* 0-100 */
	KE_BLE_OP_SET_LED = 5,       /* 0-100 */
	KE_BLE_OP_APPLY = 6,         /* 连 Wi-Fi + claim + 保存 */
	KE_BLE_OP_GET = 7,           /* 立刻回一帧 STATE */
	KE_BLE_OP_REBOOT = 8,
	KE_BLE_OP_CLEAR = 9,         /* 清空配置（含令牌） */
	KE_BLE_OP_SET_LOG = 10,      /* 0-4，日志等级 */
} ke_ble_op_t;

/* STATE 帧的状态字节 */
typedef enum {
	KE_BLE_ST_IDLE = 0,
	KE_BLE_ST_CONNECTING = 1,
	KE_BLE_ST_WIFI_OK = 2,
	KE_BLE_ST_CLAIMING = 3,
	KE_BLE_ST_DONE = 4,
	KE_BLE_ST_ERROR = 5,
	KE_BLE_ST_CLEARED = 6,
} ke_ble_state_t;

/* KE_BLE_ST_ERROR 时的错误码（文本在 RESULT 里） */
enum {
	KE_BLE_ERR_NONE = 0,
	KE_BLE_ERR_BAD_ARG = 1,
	KE_BLE_ERR_WIFI = 2,
	KE_BLE_ERR_CLAIM = 3,
	KE_BLE_ERR_SAVE = 4,
	KE_BLE_ERR_STACK = 5,
	KE_BLE_ERR_NO_CODE = 6,
};

typedef struct {
	uint8_t op;
	uint8_t value;          /* volume / led / log level */
	char ssid[33];
	char pass[65];
	char url[96];
	char code[16];
} ke_ble_req_t;

/* 进配置模式：注册 GATT + 起广播 + 起日志泵。false = 协议栈没起来 */
bool ke_ble_config_start(void);
void ke_ble_config_stop(void);

bool ke_ble_connected(void);
int  ke_ble_mtu(void);

/* 结果文本（先 set_result 再 state，App 收到通知后读 RESULT） */
void ke_ble_set_result(const char *fmt, ...);
void ke_ble_state(int state, int code);

/* app_task 取一条待执行命令；没有就返回 false */
bool ke_ble_take_req(ke_ble_req_t *out);

/* 日志流：把 ke_log 环形缓冲里的东西发到手机 */
void ke_ble_log_push(const char *data, int len);
