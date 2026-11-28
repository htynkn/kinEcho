// SPDX-License-Identifier: Apache-2.0
/*
 * AP 侧 lwip 的 Wi-Fi 钩子补丁
 *
 * 背景：本 SDK（release/v3.1.1.9）里这两个函数只有 CP 侧实现
 * （cp/components/bk_wifi/src/wifi_netif.c），但 AP 侧的
 *   ap/components/lwip_intf_v2_1/lwip-2.1.2/port/net.c
 *   ap/components/lwip_intf_v2_1/lwip-2.1.2/src/core/ipv4/dhcp.c
 * 在 CONFIG_WIFI_ENABLE=1 时会引用它们，于是链接直接报 undefined reference。
 *
 * 本项目的在线判断完全靠自己轮询 bk_wifi_sta_get_link_status()，
 * 不依赖这两个回调，所以留空实现即可（不影响 DHCP 本身）。
 */
void wifi_netif_notify_sta_disconnect(void)
{
	/* AP 侧无对应实现，故意留空 */
}

void wifi_netif_call_status_cb_when_sta_dhcp_timeout(void)
{
	/* 同上：我们的在线状态由 ke_net.c 轮询，不靠这个回调 */
}
