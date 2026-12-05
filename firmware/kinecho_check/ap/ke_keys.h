// SPDX-License-Identifier: Apache-2.0
/*
 * 两个机械轴按键（低有效，板上有 10k 上拉）
 *
 * KEY1 = 按住说话，KEY2 = 拍一下听。
 * 主循环每 10 ms 调一次 ke_keys_poll() 做软件消抖；
 * 阻塞循环（网络收包、放音）里用 ke_key_raw_down() 直接读脚，
 * 这样按住键能立刻打断正在进行的网络操作。
 */
#pragma once

#include <stdbool.h>

typedef enum {
	KE_KEY_1 = 0,   /* P3：按住说话 */
	KE_KEY_2,       /* P4：拍一下听 */
	KE_KEY_COUNT
} ke_key_id_t;

void ke_keys_init(void);

/* 每 10 ms 调一次：更新消抖后的状态，并记录按下/松开边沿 */
void ke_keys_poll(void);

bool ke_keys_down(ke_key_id_t id);

/* 取走"刚按下"/"刚松开"边沿，取过就清零 */
bool ke_keys_take_press(ke_key_id_t id);
bool ke_keys_take_release(ke_key_id_t id);

/* 不做消抖，直接读引脚：阻塞循环里用来快速响应 */
bool ke_key_raw_down(ke_key_id_t id);

/* 打印两个键的原始电平（上板核对极性/接线用） */
void ke_keys_log_raw(const char *why);
