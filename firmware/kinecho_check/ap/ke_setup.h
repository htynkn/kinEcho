// SPDX-License-Identifier: Apache-2.0
/*
 * 蓝牙配置模式（无屏设备的"设置界面"）
 *
 * 触发：同时按住两个键 ≥ KE_SETUP_HOLD_MS（录音中也可以，会放弃这段录音）。
 * 过程：
 *   1. 起 softap `KinEcho-Setup`（开放网络，DHCP 自动分配），LED 琥珀三闪
 *   2. 起 BLE 从机（广播名 KinEcho，服务 0xFE00，见 ke_ble.h）
 *   3. 手机 App 连上后读 INFO 看配置、订阅 LOG 看日志
 *   4. App 写：Wi-Fi 名称/密码、服务端地址、配对码、音量、灯亮度，最后 APPLY
 *   5. 这里负责：改配置 → 连 STA → 调 /devices/claim 拿设备令牌
 *      成功：存 easyflash，STATE 通知 + RESULT 文本，5 秒后退出配置模式
 *      失败：**完整回滚**到进配置前的配置，App 上显示原因，可以重试
 *   6. 停广播、断开连接，恢复 STA 连接
 *
 * 回滚很重要：这是无屏设备，配错一次如果留下半套配置（新 Wi-Fi + 旧令牌），
 * 用户没法从设备上看出问题，只能拆机烧录。
 */
#pragma once

/* 返回 0 = 配对成功并已保存；1 = 超时/用户按键取消；<0 = softap 起不来 */
int ke_setup_run(void);
