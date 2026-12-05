#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""给 SDK 打 KinEcho 必需的补丁（幂等，可重复执行）。

为什么需要这个脚本
------------------
本项目要 **Wi-Fi + BLE 同时开**：Wi-Fi 传语音，BLE 给手机 App 做配置。

SDK 里 `ap/components/bk_bluetooth/soc/bk7236/bluetooth.c` 的实现还是老版本：

  1. `bt_rf_pll_ctrl_wrapper()` 引用 `rf_pll_ctrl()` 和 `CMD_RF_WIFIPLL_HOLD_BIT_SET`
     等符号，而这些定义被同文件里的 `#if 0` 关掉了 → 编译直接报错；
  2. `evm_stop_bypass_mac()` / `rs_deinit()` 是 CP 侧产测函数，AP 侧只有声明，
     `CONFIG_WIFI_ENABLE=1` 时会被调用 → 链接 undefined。

CP 侧同名文件已经换成新的 RF 仲裁 API（`rf_pll_ctrl(MODULE_TYPE_BLE_BT, ...)`），
但 AP 侧只是 HCI over IPC 的 host，RF 仲裁本来就该由 CP 做，所以 AP 侧这三处
保持 no-op 是正确语义，不是"绕过"。

SDK 目录不在本仓库里（由 `SDK_DIR` 指定），补丁不能靠 git 携带，
所以做成脚本，由 `build.sh` 在编译前调用。脚本幂等：已经打过就跳过。
"""

import sys
from pathlib import Path

MARK = "KinEcho SDK patch"

PATCHES = [
    (
        """static uint32_t bt_rf_pll_ctrl_wrapper(uint32_t set)
{
#if CONFIG_WIFI_ENABLE
    uint32_t cmd = (set ? CMD_RF_WIFIPLL_HOLD_BIT_SET : CMD_RF_WIFIPLL_HOLD_BIT_CLR);

    return rf_pll_ctrl(cmd, RF_WIFIPLL_HOLD_BY_BLE_BIT);
#else
    return 0;
#endif
}""",
        """/* KinEcho SDK patch: AP 没有 rf_pll_ctrl（RF 仲裁在 CP），原实现引用 #if 0 的
 * 老 API，Wi-Fi + BLE 同时开会编译不过。AP 只是 HCI over IPC 的 host，
 * RF PLL hold 交给 CP 的 arbiter，这里保持 no-op。 */
static uint32_t bt_rf_pll_ctrl_wrapper(uint32_t set)
{
    (void)set;
    return 0;
}""",
    ),
    (
        """static void evm_stop_bypass_mac_wrapper(void)
{
#if CONFIG_WIFI_ENABLE
    extern void evm_stop_bypass_mac(void);
    evm_stop_bypass_mac();
#endif
}

static void rs_deinit_wrapper(void)
{
#if CONFIG_WIFI_ENABLE
    extern void rs_deinit();
    rs_deinit();
#endif
}""",
        """/* KinEcho SDK patch: evm_stop_bypass_mac / rs_deinit 是 CP 侧产测函数，
 * AP 侧只有声明没有实现。AP 不做 RF 产测，置空即可。 */
static void evm_stop_bypass_mac_wrapper(void)
{
}

static void rs_deinit_wrapper(void)
{
}""",
    ),
]

TARGET = "ap/components/bk_bluetooth/soc/bk7236/bluetooth.c"


def main() -> int:
    sdk = Path(sys.argv[1] if len(sys.argv) > 1 else "~/armino/bk_avdk_smp").expanduser()
    f = sdk / TARGET
    if not f.is_file():
        print(f"!! 找不到 {f}（SDK_DIR 对吗？）")
        return 1

    src = f.read_text()
    if MARK in src:
        print(f"==> SDK 补丁已存在，跳过：{f}")
        return 0

    for i, (old, new) in enumerate(PATCHES, 1):
        if old not in src:
            print(f"!! 第 {i} 处补丁匹配失败，SDK 版本可能变了：{f}")
            return 1
        src = src.replace(old, new, 1)

    f.write_text(src)
    print(f"==> 已给 SDK 打 BLE 补丁：{f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
