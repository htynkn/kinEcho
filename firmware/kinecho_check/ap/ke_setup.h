// SPDX-License-Identifier: Apache-2.0
/*
 * 配网模式（无屏设备的"设置界面"）
 *
 * 触发：同时按住两个键 ≥ KE_SETUP_HOLD_MS（录音中也可以，会放弃这段录音）。
 * 过程：
 *   1. 起 softap `KinEcho-Setup`（开放网络，DHCP 自动分配），LED 琥珀三闪
 *   2. 起 80 端口的配网页（ke_web）
 *   3. 家长连上 softap，浏览器打开 http://192.168.188.1/
 *      （SDK 内置的 DNS 只会回 REFUSED，做不了域名劫持，所以用固定 IP）
 *   4. 页面填：Wi-Fi 名称/密码、服务端地址、配对码 → POST /save
 *   5. 这里负责：改配置 → 重连 STA → 调 /devices/claim 拿设备令牌
 *      成功：存 easyflash，页面显示成功，8 秒后退出配网模式
 *      失败：**完整回滚**到进配网前的配置，页面显示原因，可以重试
 *   6. 关页面、关 AP，恢复 STA 连接
 *
 * 回滚很重要：这是无屏设备，配错一次如果留下半套配置（新 Wi-Fi + 旧令牌），
 * 用户没法从设备上看出问题，只能拆机烧录。
 */
#pragma once

/* 返回 0 = 配对成功并已保存；1 = 超时/用户按键取消；<0 = softap 起不来 */
int ke_setup_run(void);
