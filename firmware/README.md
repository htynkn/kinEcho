# KinEcho 固件开发与烧录笔记

> 这份文档是 2026-11-27 第一次给实物板子烧录时踩出来的经验，按「照着做就能复现」写的。
> 平台：Ubuntu 24.04 x86_64，模组：立创 `LC-OPEN-BK7258-MOD`（C55863540）。

---

## 0. 当前固件：语音留言盒（2026-11）

`kinecho_check/ap/` 已经从"探针"变成了真正的应用固件：按住 KEY1 说话 → 上传自家服务器；
长轮询收父母留言 → 绿灯呼吸；拍 KEY2 依序播放。协议与灯效语义见
[`../docs/protocol.md`](../docs/protocol.md)。

### 0.1 要改的只有**本机私密配置**（不入 git）

Wi-Fi 口令、服务端地址、设备令牌都是**私密信息，不写进源码**。两条路，任选：

**A. 运行期配（推荐）** —— 烧完板用串口把配置写进 easyflash，不碰代码：

```bash
./tools/build.sh flash                 # 没有私密配置也能编译，设备进“待配对”状态
python3 tools/cmd.py "kinecho wifi MyHomeWiFi 我的Wi-Fi口令"
python3 tools/cmd.py "kinecho host kinecho.example.com 443"   # 或 192.168.1.10 8000
python3 tools/cmd.py "kinecho claim ABCD-EFGH" --wait 10      # 配对码在 App“设置 → 生成配对码”里拿
python3 tools/cmd.py "kinecho show"
python3 tools/cmd.py "kinecho volume 70"        # 音量 0-100（也可在 App 里拖）
python3 tools/cmd.py "kinecho led 80"           # 灯亮度 0-100
python3 tools/cmd.py "kinecho log 3"            # 日志等级 0 关 / 1 错误 / 2 警告 / 3 信息 / 4 调试
```

> **串口上必须走 `ap_cmd`。** UART 接的是 CP 核的 shell，它只把 `ap_cmd <命令>`
> 转给 AP，所以终端里直接敲 `kinecho show` 会得到 `cmd NOT found: kinecho.`。
> 正确写法是 `ap_cmd kinecho show`；`tools/cmd.py` 会自动补这个前缀。
> 蓝牙配置/配对出问题先用 `python3 tools/cmd.py "kinecho cfgdump"` 看 flash 里到底存了什么。

**B. 编译期兜底** —— 首次烧板不想每次配，就把模板复制成不入库的 `ke_local.h`：

```bash
cp ap/ke_local.h.example ap/ke_local.h   # 已在 .gitignore 里
# 填 KE_WIFI_SSID / KE_SERVER_HOST …（只填需要的）；令牌建议留空，用 claim 拿
```

**C. 蓝牙配置（真正无屏可用的那一套）** —— 两键同时按住 5 秒
（蓝牙只做配置；语音上传/长轮询/播放回执仍然走 Wi-Fi）：

```
[t0] LED 琥珀三闪 + 两声提示音，设备开始广播 KinEcho-XXX（XXX 由 MAC 算出，一台设备固定）
[t1] 手机 App「蓝牙配置」页扫到它 → 连上（手机不用离开原来的 Wi-Fi）
[t2] App 里填：Wi-Fi 名称/密码、服务端地址 https://你的域名、配对码（App“设置”里生成）
     同一页还能拖音量、灯亮度、日志等级，并实时看设备日志
[t3] 点「应用配置」：设备连 Wi-Fi → claim 拿令牌 → 写 flash
     成功：STATE 通知“配置完成”，5 秒后自动退出配置模式
     失败：整体回滚到原配置，App 上直接显示原因（Wi-Fi 密码不对 / 配对码过期 / 地址格式错）
```

蓝牙协议（服务 0xFE00、各特征值、命令帧格式）见 [`../docs/protocol.md`](../docs/protocol.md) §4.4。
5 分钟没配完，或按一下任意键，都会关广播回到正常模式。

优先级：easyflash 配置区 > `ke_local.h` > 空默认值。
两者都没有时设备仍能启动（不是砖），只是拒工作等配（琥珀三闪 + 串口提示）。

非敏感的东西（引脚、⾳频参数、超时）在 `ap/kinecho_config.h`，可以随便改。

### 0.2 同时开 Wi-Fi + BLE 踩到的 SDK 坑（`tools/sdk_patch.py` 已处理）

**AP 侧 `bk_bluetooth/soc/bk7236/bluetooth.c` 还在用被 `#if 0` 关掉的老 RF API。**
`CONFIG_WIFI_ENABLE=1` 时 `bt_rf_pll_ctrl_wrapper()` 会引用 `rf_pll_ctrl()` 和
`CMD_RF_WIFIPLL_HOLD_BIT_SET` 这些"只在 CP 侧存在"的符号，直接编译/链接失败；
另外 `evm_stop_bypass_mac()` / `rs_deinit()` 也是 CP 侧产测函数。

AP 侧只是 HCI over IPC 的 host，RF 仲裁本来就该由 CP 做，所以这三处保持 no-op
是正确语义。SDK 不在本仓库里，补丁由 `tools/build.sh` 在编译前调用
`tools/sdk_patch.py` 打到 SDK 树上（幂等，打过就跳过）。

CP 侧本来就是 `CONFIG_BLUETOOTH=y` + `CONFIG_BLE=y` + `CONFIG_WIFI_ENABLE=y`，
BLE controller 和 Wi-Fi 的共存由 CP 负责，不需要额外配置。

1. **AP 侧 lwip 缺两个符号。**
   `ap/components/lwip_intf_v2_1/.../port/net.c` 与 `src/core/ipv4/dhcp.c`
   在 `CONFIG_WIFI_ENABLE` 下会引用 `wifi_netif_notify_sta_disconnect()` 和
   `wifi_netif_call_status_cb_when_sta_dhcp_timeout()`，而这两支**只有 CP 侧实现**
   （`cp/components/bk_wifi/src/wifi_netif.c`），链接必然 undefined。
   仓库里用 `ap/ke_wifi_shim.c` 补空实现（在线状态由 `ke_net.c` 轮询
   `bk_wifi_sta_get_link_status()`，不依赖这两个回调）。

### 0.3 关键实现约定（细节见 docs/protocol.md §5）

| 事项 | 做法 |
|---|---|
| 采样率 | DMIC 32 kHz 采集，2:1 抽取成 16 kHz WAV；上传/下载/播放统一 16 kHz |
| DMIC 出数据 | `bk_aud_dmic_init/start` 之后必须置 `AUD_CONFIG.bit3 (adc_en)` |
| I2S 播放 | `I2S_GPIO_GROUP_1`，16 bit 样点写 uint32 低半字，左右声道各写一次 |
| WS2812B | 无 SDK 驱动：DWT 周期计数器做 ns 延时，直接写 GPIO 配置寄存器 bit1，24 bit 关中断 |
| 缓冲 | 全部 `psram_malloc`：录音 1.25 MB + WAV 0.64 MB + 下载 2 MB |
| 阻塞与按键 | 收包用 40 ms 切片 + abort 回调，长轮询/I2S 播放都能被按键立刻打断 |
| 线程 | 只有 `app_task`（业务顺序）+ `ke_led_task`（20 ms 灯效），不用队列和锁 |
| 语音提示 | 离线 TTS → IMA ADPCM 编进 flash（`ke_voice.c`），解码后走同一条 I2S；同样可被按键打断 |

### 0.5 状态怎么让人听懂（灯 + 语音）

灯只能表达“在干什么”，表达不了“为什么”：实测时“黄灯慢闪”和“黄灯三闪”几乎没人分得清。
所以每个关键状态都配一句人声，时长/容量的账算在下面：

| 触发 | 语音 |
|---|---|
| 开机有 Wi-Fi 配置 | 正在连接网络 |
| 连上 / 没连上 | 网络已连接 / 网络连不上，正在重试 |
| 两键 5 s | 进入蓝牙配置模式，请打开小伴音盒 App |
| 配对成功 | 配对成功（蓝牙配置路径补一句“请在滴声后说话”） |
| 开机未配对 | 还没有配对，请同时按住两个按键五秒 |
| 收到新留言 | 你有一条新消息 |
| 开机就绪（已配对） | 按住左边按键说话，拍一下右边按键收听 |
| 上传成功 / 失败 | 消息已经发送 / 发送失败，请再说一次 |
| 录音时没网 | 网络还没连上，请稍后再试 |
| 按下 KEY1 | 单短“滴”（提示语里说的就是它） |

> 改了文案要重新生成素材：`pip install edge-tts` + `ffmpeg`，然后 `./tools/gen_voice.py`。
> 仓库里入库的是生成好的 `ke_voice_data.c`；本次只把 `SETUP` 的文案改成
> “进入蓝牙配置模式，请打开小伴音盒应用”，音频素材没重新生成（本机没装 edge-tts），
> 所以现在板上播的还是旧台词。

素材不是手录的：`firmware/tools/gen_voice.py` 用 edge-tts 合成中文（`zh-CN-XiaoxiaoNeural`），
ffmpeg 转 16 kHz 单声道、去首尾静音、峰值归一化，再编成 4 bit IMA ADPCM。
目前 12 句 / 22.6 s / **176 KB**，AP 分区占用从 48% 涨到 **65%（顶余 390 KB）**。

- 解码器和 Python 编码器必须严格互逆，脚本里拿 `adpcm_decode` 回算 SNR（实测 26~33 dB）自检；
- 产物 `ap/ke_voice_data.c` + `ap/ke_voice_ids.h` **入库**，编译不需要网络；
- 只有改文案/换音色才需要重跑脚本（`pip install edge-tts`，缓存放在 `tools/.voice_cache/`，不入库）。

### 0.4 烧板后的预期日志

```
KINE KinEcho 启动
KE-CFG 配置：easyflash 里没有记录，用编译期默认值
KE-CFG 配置：server=(空):80(http) fallback=- device=kinecho wifi=(空) token=(未配对)
KE-CLI 注册 kinecho 命令：0（串口输 `ap_cmd kinecho` 看用法）
KE-LED led init: DWT cycle counter ok
KE-AUD i2s init = 0
KE-AUD dmic init=0 start=0 cfg=0x0001bb29
KE-KEY keys init: KEY1=P3 KEY2=P4
KE-VOICE 语音提示就绪：12 句，解码缓冲 108 KB
KINE 还没配对：同时按住两个键 5 秒进蓝牙配置，或串口输 `ap_cmd kinecho claim <配对码>`
（此时会有语音：“还没有配对，请同时按住两个按键五秒”）

# 串口配好之后重启：
KE-NET 连接 Wi-Fi "MyHomeWiFi" …
KE-NET 已联网，IP=192.168.1.50 dns=192.168.1.1 服务端=kinecho.example.com:443
KINE 就绪：按住 KEY1 说话，拍 KEY2 听，长按 KEY2 重播最新一条（最新 #0）
（语音：“按住左边按键说话，拍一下右边按键收听”）
```

> 配置相关日志比之前多了一行**回读校验**：
> `配置：回读 288 字节，和写入一致（crc=…）`。
> 看到“和写入不一致”就说明 easyflash 写/读出了问题，不是配对流程的错。

---

## 1. 环境搭建

### 1.1 SDK

```bash
mkdir -p ~/armino && cd ~/armino
git clone --depth 1 -b release/v3.1.1.9 \
  https://gitee.com/bekencorp/bk_avdk_smp.git bk_avdk_smp
```

- GitHub 源 `github.com/bekencorp/bk_avdk_smp` 国内经常拉不动，**用 Gitee 镜像**。
- `--depth 1` 后体积约 **826 MB**。
- 立创开发板文档用的分支就是 `release/v3.1.1.9`，与模组出厂固件同源（实测 bootloader 前 32 字节完全一致）。

### 1.2 工具链：必须恰好是 10.3-2021.10

Armino 编译参数带 `-mcmse`，且大量依赖老版本 newlib 行为，**系统自带的 gcc 13 编不过**。

```bash
# 华为云镜像，实测 10 MB/s；ARM 官网直连只有 1 KB/s（149MB 要 35 小时）
curl -L -o gcc103.tar.bz2 \
  "https://mirrors.huaweicloud.com/openharmony/compiler/gcc-arm-none-eabi/10.3/linux/gcc-arm-none-eabi-10.3-2021.10-x86_64-linux.tar.bz2"
mkdir -p ~/armino/toolchain
tar -xjf gcc103.tar.bz2 -C ~/armino/toolchain
~/armino/toolchain/gcc-arm-none-eabi-10.3-2021.10/bin/arm-none-eabi-gcc --version
# 期望: 10.3.1 20210824 (release)
```

**不需要 sudo / 不需要装到 `/opt`。** `ap/middleware/soc/bk7258_ap/soc_config.mk`
里写死了 `/opt/gcc-arm-none-eabi-10.3-2021.10/bin`，但 GNU make 的**命令行变量优先级高于
makefile 内部赋值**，所以直接传变量即可覆盖（见 2.1）。

### 1.3 Python 依赖

SDK 的构建脚本用 `/usr/bin/python3`（不是 venv 里的），Ubuntu 24.04 有 PEP 668 限制：

```bash
/usr/bin/python3 -m pip install --user --break-system-packages \
  -i https://pypi.org/simple \
  click_option_group pycryptodome cryptography kconfiglib openpyxl
```

- **清华源缺 `click_option_group`**，必须显式指定 `-i https://pypi.org/simple`。
- 不能 `--break-system-packages` 装到系统目录（权限不够），要配 `--user`。
- 少了会分别报：`No module named 'click_option_group'`、`No module named 'Crypto'`。

---

## 2. 编译

### 2.1 一条命令

```bash
cd firmware/tools
./build.sh          # 同步仓库工程 -> SDK，然后编译
./build.sh flash    # 编译 + 烧录（烧录时按板上 RST）
./build.sh sync     # 只同步，不编译
```

首次全量编译约 1~2 分钟（729 个 ninja 任务）。脚本做四件事：

1. 若 `$SDK_DIR/projects/kinecho_check` 不存在，从 `projects/app` 模板建一份（顺带拿到 `sub.bin`）；
2. `rsync --delete` 把 `firmware/kinecho_check/`（ap/ + cp/ + partitions/ + Makefile 等）盖过去，
   只保留 `build/` 与 `cp/config/<chip>/sub.bin`；
3. `make bk7258`（内部先编 CP 再编 AP，最后拼 `all-app.bin`）；
4. 打印 CP / AP 两侧 `32K / DMIC / I2S` 的实际生效值（见 5.7）。

> 直接手敲 `make` 也行，但当前 shell 里 `python3` 有可能指向 `~/.platformio/penv/bin/python3`，
> SDK 脚本会报 `ModuleNotFoundError: click_option_group`。`build.sh` 用一个临时目录把
> `python3` 钉到 `/usr/bin/python3` 来规避（依赖装在那儿，见 1.3）；烧录仍用 platformio 的
> venv（pyserial 在那儿）。

### 2.2 产物

`build/bk7258/<工程名>/package/` 下：

| 文件 | 大小 | 用途 |
|---|---|---|
| `all-app.bin` | ~2.0 MB | **原始 flash 镜像，直接从 0x0 写入** |
| `all_final_qspi_dl.bin` | ~2.1 MB | BKFIL 的容器格式（开头是 `QSPI_DL` 魔数），**不能直接烧** |
| `app_pack.rbl` | ~1.0 MB | OTA 包 |

> **关键结论**：`all-app.bin` 的头部是 ARM 向量表（`00 00 03 28 c1 01 00 02 ...`），
> 与出厂 flash 0x0 处的内容格式完全一致 —— 它就是要写进 flash 0 地址的裸镜像。
> `all_final_qspi_dl.bin` 多了 `QSPI_DL` 头部，是给 `bk_loader` 解析用的，手写烧录器不用它。

### 2.3 工程目录（仓库即真源）

仓库里放的就是**完整 Armino 工程**，不再是「只放一个 ap_main.c、其余靠手动 cp 模板」：

```
firmware/kinecho_check/
├── CMakeLists.txt  Makefile  pj_config.mk  app.rst
├── ap/                                  # CPU0：应用核
│   ├── ap_main.c                        # 本项目的固件源码
│   ├── CMakeLists.txt
│   └── config/bk7258_ap/{config,usr_gpio_cfg.h,no_cli.config,lwipopts_custom.h,mbedtls_custom_config_file.h}
├── cp/                                  # CPU1：通信核（BLE/Wi-Fi 控制器 + 32K 时钟源 + 电源管理）
│   ├── cp_main.c
│   ├── CMakeLists.txt
│   └── config/bk7258/{config,no_cli.config,usr_gpio_cfg.h,qspi_dl.csv}
└── partitions/bk7258/{auto_partitions.csv,ram_regions.csv}
```

**CP 也是从源码编的，`cp/config/bk7258/config` 改了真的会进固件**：`make bk7258` 会先
`make -C cp` 再 `make -C ap`，然后 `bk_build_package.py` 把 `bk7258/app.bin`（CP）和
`bk7258_ap/app.bin`（AP）分别按 `primary_cp_app` / `primary_ap_app` 分区拼进 `all-app.bin`。
（`tools/build_tools/build_process/bk_sdk/bk_sdk_project.py` 里 `apps_info` 就是这么分派 `app.bin`/`app1.bin` 的。）

两处**不入库**的东西：

| 路径 | 原因 |
|---|---|
| `build/` | 编译产物，跟着 SDK 走 |
| `cp/config/<chip>/sub.bin`（145 KB） | 只在生成 BKFIL 容器 `all_final_qspi_dl.bin` 时被 `dl_qspi.py` 引用（找不到会报 `sub.bin is not found`），**不是 CP 的编译产物**；`build.sh` 会自动从模板补 |

工程名只用小写字母、数字、下划线。

---

## 3. 硬件引脚（实测权威）

来源：立创EDA「亲呼机」工程原理图导出 + 立创 BK7258 引脚在线工具 + SDK `gpio_map.h` 三方交叉核对。

| 模组脚 | 模组名 | 网络 | BK7258 复用 | 用途 |
|---|---|---|---|---|
| 1, 40, 44, 59, 64, 68, 75 | GND | GND | — | 地 |
| 2 | 3V3 | V3.3 | — | 供电（U4 ME6217 LDO 输出）|
| 3 | RST | RST | — | 复位键 SW2 另一端接 GND |
| 9 | **P25** | BAT_ADC | `ADC1` | 电池电压（R6/R13 10k 半分压） |
| 13 | **P9** | DMIC_DAT | `DMIC1_DAT` | 双麦数据（R9/R10 各 22Ω 合并） |
| 14 | **P8** | DMIC_CLK | `DMIC1_CLK` | 双麦时钟（R7 22Ω） |
| 25 | **P4** | KEY2 | 普通 GPIO | U9 MX 轴（低有效，R12 10k 上拉） |
| 26 | **P3** | KEY1 | 普通 GPIO | U8 MX 轴（低有效，R11 10k 上拉） |
| 30 | **P16** | LED-IN | `SPI0_MOSI` | WS2812B（R3 100Ω） |
| 33 | **P19** | CTRL | 普通 GPIO | NS4168 SHUTDOWN（R8 10k 下拉） |
| 34 | **P43** | I2S1_DOUT | `GPIO_DEV_I2S2_DOUT` | 功放 SDATA |
| 36 | P10 | RXD | `UART0_RXD` | 烧录/日志串口 RX |
| 37 | P11 | TXD | `UART0_TXD` | 烧录/日志串口 TX |
| 38 | **P41** | I2S1_SYNC | `GPIO_DEV_I2S2_SYNC` | 功放 LRCLK |
| 39 | **P40** | I2S1_SCK | `GPIO_DEV_I2S2_CLK` | 功放 BCLK |
| 65 | VDDGPIO | 仅接 C16 1µF | — | 内部 LDO 输出，**只接电容是对的**，不要接电源 |

### 3.1 三个命名陷阱

1. **I2S 名字有两套。** 原理图网名和立创引脚工具写 `I2S1_SCK/SYNC/DOUT`，
   但 SDK 的 `gpio_map.h` 对 GPIO_40/41/43 用的是 `GPIO_DEV_I2S2_*`。
   **固件里用 `I2S_GPIO_GROUP_1`**（= GPIO40/41/42/43），驱动内部自动映射成 I2S2 的寄存器，
   照 README 写 "I2S1" 会没有输出。
2. **DMIC 不在立创引脚工具里显示。** 工具只列了 P8=`I2S0_DIN`/`32K_XO`、P9=`I2S0_DOUT`/`32K_XI`，
   但 SDK `gpio_map.h` 里这两个脚确实有 `GPIO_DEV_DMIC1_CLK`/`DMIC1_DAT`，
   且 `bk_aud_dmic_init()` 内部就是硬编码把 GPIO_8/9 复用过去的。以 SDK 为准。
3. **P8/P9 复用 32.768kHz 晶振脚。** 用了 DMIC 就不能外挂 32K 晶振，走 NTP 校时（与设计一致）。

---

## 4. 烧录（重点，坑最多）

### 4.1 硬件连接

只用 **4 根线**：`GND` / `VCC` / `TX` / `RX`（交叉）。CH340（`1a86:7523`）即可。

**注意事项：**
- H1 排针的 **H1.5 / H1.6 是空的，RST 没有引到排针**。所以下载器的 DTR/RTS 无法复位板子，
  **必须人工按 RST 键**进下载模式。
- 不要让下载器的 3V3 给板子供电（CH340 模块的 3V3 只有几十 mA，带不动 BK7258 的 Wi-Fi 峰值）。
  用电池 + 总开关，只接 GND/TX/RX。

### 4.2 进下载模式：靠 RST + 持续发同步包

BK7258 复位后会短暂监听 UART 下载协议，同步包是固定 5 字节：

```
01 e0 fc 01 00         # CMD_LinkCheck
```

正确回复：`04 0e 01 00`（前导 + 响应码 0x01 + 成功 0x00）。

- **必须一边循环发同步包，一边按 RST**，撞上复位窗口才能进下载模式。
- 下载模式**有超时**（几十秒无交互就退回正常启动），所以「进模式」和「后续操作」
  必须在同一个进程里做完，中间不能断。
- 空片复位后**不会吐 UART 日志**，所以「等日志」验证不通，只能靠协议握手判断。

### 4.3 核心坑：SPI flash 块保护位（SR）

**现象**：写入在 `0xD000` 处失败，反复报

```
Writing 4k failure @ 0xd000 (Chip CRC value ... does not match ...)
Erase failed - flash protected; found non-0xFF bytes @ 0xd000
```

但同一片 flash 的 `0x600000` 处擦除、写入、回读全部正常。

**根因**：出厂固件把 flash 的 BP（block protect）位设上了。

```
SR1 = 0x38   ->   BP[3:0] = 1110   ->  低地址区被写保护
```

**解法**：烧录前先清状态寄存器。

```python
s.flash_write_sr(0x00, size=1, mask=0xFF)    # 清 SR1
s.flash_write_sr(0x00, size=2, mask=0xFFFF)  # 清 SR2
```

清完之后 `0xD000` / `0x11000` / `0x20000` 全部擦除正常。

> 注意：`bk7231tools` 的 `flash_erase_block()` 自带 CRC 擦除校验，
> 而这个工具源码里自己写着「非 BootROM 芯片在 CMD_CheckCRC 之后不允许 unprotect-by-erase」。
> 大范围擦除时把 `flash_erase_checked` 置 True 可跳过这套校验，只用 4K 写入时的逐块 CRC 兜底。

### 4.4 波特率

**921600 可用**，`set_baudrate(921600)` 后链路正常。2.0MB 镜像全程约 **43 秒**：

| 阶段 | 耗时 |
|---|---|
| 32 × 64K 擦除 | ~15s |
| 512 × 4K 写入 + 逐块 CRC 校验 | ~32s |

115200 下写入约需 7 分钟，能提就提。

### 4.5 烧不坏

ROM 下载模式固化在芯片掩膜 ROM 里，**和 flash 内容无关**。哪怕擦了一半断电、
bootloader 全没了，按 RST 一样能重新进下载模式烧回来。所以试验可以放心做。

### 4.6 工具

`bk7231tools`（`pip install "bk7231tools[cli]"`）虽然是给 BK7231 写的，
但底层 UART 下载协议对 BK7258 完全可用，只是不认识这颗芯片：

```
Unknown bootloader CRC - 0xDB32D252 - please report this on GitHub issues!
Unknown SCTRL_CHIP_ID - 0x0
flash_id = c8 65 17     # GigaDevice，0x17 是容量码 = 8MB
```

`chip_type` / `bootloader_type` 会是 `None`，`protocol_type` 是 `FULL` —— 不影响读写。

官方 `bk_loader`（BKFIL v4 Linux CLI）在 `https://dl.bekencorp.com/tools/bkfil/v4/cli`，
但该站点有 SafeLine WAF 拦截（HTTP 468），脚本化下载拿不到。SDK 里也不带。

现成脚本：`firmware/tools/bk_flash.py`（烧录）、`firmware/tools/bk_probe.py`（只读诊断）。

---

## 5. 固件编程要点

### 5.1 头文件坑

```c
#include <driver/aud_dmic.h>      // 正确：它会带进 aud_common.h
// #include <driver/aud_types.h>  // 错误：AUD_CLK_* 与 aud_common.h 重复定义，编译报 conflicting types
```

`gpio_dev_map()` / `gpio_dev_unmap()` 的声明在 `ap/middleware/driver/bk7258_ap/gpio_driver.h`，
**不在工程的 include 路径里**，直接自己声明最省事：

```c
bk_err_t gpio_dev_map(gpio_id_t gpio_id, gpio_dev_t dev);
bk_err_t gpio_dev_unmap(gpio_id_t gpio_id);
```

### 5.2 用 GPIO 前先解除第二功能

模组的默认引脚配置（`ap/config/bk7258_ap/usr_gpio_cfg.h`）把大量引脚设成了 LCD/SDIO/QSPI 复用。
当普通 GPIO（按键、功放 CTRL）用之前必须：

```c
gpio_dev_unmap(GPIO_3);          // 清掉 SDIO/QSPI 第二功能
bk_gpio_enable_input(GPIO_3);
bk_gpio_pull_up(GPIO_3);
```

### 5.3 WS2812B 用 SPI 驱动，别位翻转

`P16` 有 `SPI0_MOSI` 功能，用 SPI 编码比 GPIO 位翻转可靠得多（不受 XIP cache、中断影响）：

- 每个 WS2812 位用 3 个 SPI bit：`'0' -> 100`、`'1' -> 110`
- SCK = 2.4 MHz（1 bit = 0.4167 µs），24 bit → 72 bit → 9 字节
- 发送后给 **>50 µs 低电平**锁存（`rtos_delay_milliseconds(1)` 足够）
- WS2812B 由 3.3V 供电，蓝/白通道偏暗，**单灯只用红/绿/琥珀**

### 5.4 I2S 播放节奏

`bk_i2s_write_data()` 直接写 DATA 寄存器，**不检查 FIFO**。必须自己等可写标志，
否则数据被丢、出来的是噪声：

```c
uint32_t ready = 0;
do { bk_i2s_get_write_ready(&ready); } while (!ready && ++guard < 100000);
bk_i2s_write_data(I2S_CHANNEL_1, &l, 1);
bk_i2s_write_data(I2S_CHANNEL_2, &r, 1);
```

NS4168 的 CTRL 拉高 = 右声道模式，单声道素材要**双声道都填**。
CTRL 上有 10k 下拉（R8），不驱动默认是关断。

### 5.5 DMIC 读 FIFO 必须看状态位

`bk_aud_dmic_get_fifo_data()` **永远返回 BK_OK**，FIFO 空时读出来是 0。
不看状态硬读，结果全是 0，会误判成「麦克风坏了」。正确做法：

```c
bk_aud_dmic_get_status(&st);
if (!(st & AUD_DMIC_FIFO_EMPTY_MASK)) {
    bk_aud_dmic_get_fifo_data(&d);   // d 低 16 位 = 一个声道，高 16 位 = 另一个
}
```

状态位定义：`AUD_DMIC_NEAR_FULL_MASK`(1<<20) / `NEAR_EMPTY_MASK`(1<<21) /
`FIFO_FULL_MASK`(1<<22) / `FIFO_EMPTY_MASK`(1<<23)。

诊断判据（本次就靠这个定位）：

| 现象 | 结论 |
|---|---|
| 一个字节都读不到 | 驱动/时钟/FIFO 没跑起来 |
| 能读到数据但全 0、峰峰值≈0 | FIFO 在出数据 ⇒ 麦克风无信号（焊接/器件） |
| 峰峰值随说话明显变化 | 麦克风正常 |

官方 `onboard_dual_dmic_mic_stream` 走的是 **DMA 从 FIFO 搬运**，量产固件应该用那条路；
手工轮询只适合验证。

### 5.6 Kconfig 开关

DMIC 驱动默认**不编译**，要把 AP 侧的工程配置里打开：

```bash
# firmware/kinecho_check/ap/config/bk7258_ap/config
CONFIG_AUDIO=y            # 默认已开
CONFIG_AUDIO_DMIC=y       # 需要手动开（模板里是 "# CONFIG_AUDIO_DMIC is not set"）
```

验证是否编进固件：

```bash
nm -A --defined-only build/.../libs/*.a | grep bk_aud_dmic_init
```

`CONFIG_I2S=y` / `CONFIG_SPI=y` 默认已开。注意 `CONFIG_SPI_DMA=1`，所以 `spi_config_t`
里带 DMA 字段，初始化时要显式 `cfg.dma_mode = SPI_DMA_MODE_DISABLE`。

### 5.7 AUD / DMIC / I2S / 32K 配置审计（本板结论）

AUD、DMIC、I2S 只在 **AP** 侧有 Kconfig 菜单（`cp/` 里没有音频驱动，别去 cp 开 DMIC）：

| 符号 | 侧 | 现值 | 作用 / 依赖 |
|---|---|---|---|
| `CONFIG_AUDIO` | AP | `y` | 音频框架总开关 |
| `CONFIG_AUDIO_DMIC` | AP | **`y`**（模板默认 n，本项目手动开） | 编 `aud_dmic_driver.c`；`bk_aud_dmic_init()` 里**硬编码** `gpio_dev_map(GPIO_8, GPIO_DEV_DMIC1_CLK)` / `gpio_dev_map(GPIO_9, GPIO_DEV_DMIC1_DAT)`，没有引脚参数 |
| `CONFIG_AUDIO_RING_BUFF` | AP | `y` | I2S 的依赖项 |
| `CONFIG_I2S` | AP | `y` | NS4168 播放（`depends on AUDIO_RING_BUFF`） |
| `CONFIG_SPI` / `CONFIG_SPI_DMA` | AP | `y` / `1` | WS2812B 用 SPI0_MOSI |

**32K 才是真正会跟 DMIC 打架的那一组**。这颗芯片把「外部 32.768 kHz 晶振」和 DMIC1
放在同一对脚上：`GPIO_8 = 32K_XO / DMIC1_CLK`，`GPIO_9 = 32K_XI / DMIC1_DAT`
（`ap/middleware/soc/bk7258_ap/soc/gpio_map.h`）。本板没焊 32K 晶振，所以必须让两侧都
**不要**走外部 32K：

| 符号 | 模板默认(AP/CP) | 本项目(AP/CP) | 说明 |
|---|---|---|---|
| `CONFIG_EXTERN_32K` | n / n | n / n | 主开关「用外部 32k 晶振」 |
| `CONFIG_LPO_SRC_26M32K` | n / n | n / n | 打开会把 26M 分频当 32K（不占脚，但 26M 常开） |
| `CONFIG_EXTERN_32K_PIN_MULT` | n / n | n / n | 打开才会把 GPIO **复用**成 `GPIO_DEV_CLK_32K_XO/XI`（`pm_clk_32k_source_switch()`） |
| `CONFIG_LPO_MP_A_FORCE_USE_EXT32K` | n / **y** | n / **n** | **模板在 CP 侧默认 y**：芯片是 MP_A 时无条件返回 `PM_LPO_SRC_X32K` |
| `CONFIG_BLUETOOTH_SUPPORT_LPO_ROSC` | - / **n** | - / **y** | 告诉 BLE 控制器 32K 来自 RC（`bt_feature_config.c: _support_lpo_rosc`） |
| `CONFIG_ROSC_CALIB_SW` | n / y | n / y | 软件校准 RC32K，走 ROSC 时必须要 |
| `CONFIG_DEFAULT_LPO_SRC` | 2 / 2 | 2 / 2 | 2 = `PM_LPO_SRC_ROSC`（`cp/include/modules/pm.h` 枚举顺序 DIVD=0/X32K=1/ROSC=2） |

为什么 `LPO_MP_A_FORCE_USE_EXT32K` 必须关（而不是只关 `EXTERN_32K`）：

1. `bk_clk_32k_customer_config_get()`（`cp/middleware/driver/pwr_clk/pwr_clk.c`）里，
   这个宏为 y 且 chip id 命中 `PM_CHIP_ID_MP_A` 时**直接**返回 `PM_LPO_SRC_X32K`，
   完全绕过 `CONFIG_EXTERN_32K`；
2. CP 启动时 `sys_hal_config_32k_source_default()`（`cp/middleware/soc/bk7258/hal/sys_pm_hal.c`）
   一旦看到 X32K，就会执行 `sys_ll_set_ana_reg5_en_xtall(1)` + 改 `itune_xtall`，
   即**打开外部 32K 晶振的模拟驱动**，并把 buck 时钟切成外部 32K；
3. 这一套是**模拟域**开关，`CONFIG_EXTERN_32K_PIN_MULT`（数字引脚复用）关着也照开不误 ——
   于是 GPIO8/9 上同时挂着「32K 晶振驱动器」和「DMIC 时钟/数据」，寄生电容、上下拉、
   idle 电流全都影响 PDM 波形。

改完 `build.sh` 会在编译结束时打印核对行，两边都应是：

```
CP: EXTERN_32K=n EXTERN_32K_PIN_MULT=n LPO_MP_A_FORCE_USE_EXT32K=n LPO_SRC_26M32K=n AUDIO_DMIC=n I2S=n
AP: EXTERN_32K=n EXTERN_32K_PIN_MULT=n LPO_MP_A_FORCE_USE_EXT32K=n LPO_SRC_26M32K=n AUDIO_DMIC=Y I2S=Y
```

副作用提醒：32K 走 RC 后，`rtos_delay_milliseconds()` / RTC 时基的精度取决于
`ROSC_CALIB_SW` 的校准周期，别再拿它当毫秒级标尺去卡软件 PDM 的时序（7.3 的坑都在这上面）。

另一个易踩点：AP 模板的 `usr_gpio_cfg.h` 里 `GPIO_9` 登记的默认第二功能是
`GPIO_DEV_I2S1_DOUT`（带 `GPIO_SECOND_FUNC_DISABLE`，上电不映射）。DMIC 驱动初始化的
时候会先 `gpio_dev_unmap()` 再映射成 `DMIC1_DAT`，所以不冲突；但**别在应用里再**
`gpio_dev_map(GPIO_9, GPIO_DEV_I2S1_DOUT)`，那等于把 DMIC 数据线抢走。

---

## 6. 硬件/文档勘误（实测）

| 项目 | README 写的 | 实际板子 |
|---|---|---|
| 3.3V 电源 | TPS63020 升降压 | **ME6217C33P5G（LDO，SOT-89-5）** |
| 充电电流 | TP4054 500mA | PROG 电阻 R5 = 5.1kΩ → **约 235mA** |
| I2S 控制器 | I2S1 | 引脚复用是 **I2S2**（SDK 里用 `I2S_GPIO_GROUP_1`）|
| 下载口 | — | H1 六脚只用了 4 个，**RST 未引出** |

模组出厂固件（立创 demo：蓝牙 A2DP + `LCKFB-xxxx` SoftAP）冷启动时还会报：

```
cal:E(103):load polar tab magic code error 0xffffffff   # RF polar 校准表缺
sensor:W(9):uncali sdmadc value:[0 0]                  # ADC 未校准
psram:W(4215):psram type(16MB) not match CONFIG_PSRAM_CAPACITY 0x00800000
```

前两条是模组 OTP 里没写工厂校准数据，会影响 Wi-Fi 发射线性度和 ADC 测电压精度。
自己烧的固件里这些日志就没了（那是立创 demo 打的），但校准缺失这个物理事实仍在。

---

## 7. 已验证通过项

| 外设 | 引脚 | 结果 |
|---|---|---|
| WS2812B | P16 | ✅ 上电亮，按键变色 |
| 喇叭 NS4168 | P19/P40/P41/P43 | ✅ 提示音可闻 |
| KEY1 / U8 | P3 | ✅ 串口检测到按下/松开 |
| KEY2 / U9 | P4 | ✅ 串口检测到按下/松开 |
| 双 PDM 麦（硬件） | P8/P9 | ❌ **电气通路全通，但芯体不换能（判定为热损伤）**，见 7.1 |
| 双 PDM 麦（DMIC 驱动） | P8/P9 | ❌ 驱动路径不出数据，见 7.2 |

### 7.1 麦克风：ASIC 正常但声学通路失效（已定案）

#### 电气通路（全部正常）

| 测点 | 方法 | 实测 | 结论 |
|---|---|---|---|
| 3.3V-A（麦供电）| 万用表 DC，C9 | **3.27V** | ✅ FB1 与供电正常 |
| DMIC_CLK | 万用表 DC，R7 | **1.31V**（方波均值）| ✅ 模组在驱动时钟 |
| DMIC_DAT | 万用表 DC，R9 | **1.49V** | ✅ 数据线在翻转 |
| DATA 推挽驱动 | 内部上拉/下拉后统计密度 | 上拉 51% / 下拉 47% | ✅ 非浮空 |

#### 比特流质量（正常）

用 4080 比特/窗口统计密度（噪声基线 σ≈0.39% = 39 单位），实测：

```
RMS ≈ 215~290     峰值 ≈ 500      超 150 窗口 ≈ 60/100
```

即存在**恒定的约 5% 密度调制**。注意：窗口从 51 比特加大到 4080 比特后，偏离值
**从 57 涨到 500**——若是统计噪声应当变小，反而变大说明这是**真实的确定性信号**，
即 PDM 麦克风静音时的 **idle 噪声整形图案（idle tone）**。**ASIC 完全正常。**

#### 声学响应（完全失效）

| 刺激 | RMS | 峰值 |
|---|---|---|
| 安静 | 242 | 500 |
| 大声说话 | 264 | 532 |
| 拍手 | 266 | 521 |
| **近距离用力吹气** | **215** | **615** |

**全部无差别。** 声孔是 0.5mm 的微孔，吹气产生的压力变化远大于说话，任何正常
MEMS 麦都会剧烈响应。**结论：声学通路没有把声音传给 MEMS 振膜。**

最可能原因（按概率）：
1. **声孔被助焊剂/助焊剂蒸汽堵塞** —— 回流焊常见问题，0.5mm 孔极易被堵
2. MEMS 振膜受热损伤
3. 器件本身缺陷（LCSC 正品，概率最低）

#### 处理

**更换 U5 / U7**（LCSC C5373237）。下次回流要点：
- 用**耐高温胶带临时封住声孔**，焊后**小心揭除**（不要用气流吹、不要抽真空）
- 焊后**不要清洗、不要超声波**
- 加热台建议 245~250°C、峰值停留 20~30 秒（230°C/60s 虽在规格内，但润湿偏慢）
- 或换一颗先验证：换完用本测试固件吹气，数字剧烈跳动即成功

### 7.2 DMIC 外设不输出时钟（SDK/芯片层问题，未解决）

> **权威记录已移到 [`docs/dmic-findings.md`](docs/dmic-findings.md)**（全部原始寄存器值、串口片段、
> 万用表读数、被排除项、疑点清单、下一步思路）。给 FAE 的问题报告在
> [`docs/beken-dmic-report.md`](docs/beken-dmic-report.md)。本节保留历史过程记录。
>
> ## ✅ 2026-11-28 晚 已解决：DMIC 可用，回放清晰
>
> **根因**：`AUD_CONFIG.bit3 (adc_en)` 必须为 1 —— DMIC 与模拟 ADC 共用同一条 CIC/抽取链，
> 而 `bk_aud_dmic_init()` 只置 `dmic_en`，导致数字链不跑（FIFO 空、GPIO8 无时钟、ADK 路径 `filled=0`）。
>
> **可用配方（已实测出声、回放清晰）**：
> ```c
> aud_dmic_config_t cfg = DEFAULT_AUD_DMIC_CONFIG();
> cfg.samp_rate = 32000;          /* 16k → PDM 1.024MHz 落在 LMD2718T 死区，别用 */
> cfg.dmic_chl  = AUD_DMIC_CHL_LR;
> cfg.clk_src   = AUD_CLK_APLL;
> bk_aud_dmic_init(&cfg);
> bk_aud_dmic_start();
> *(volatile uint32_t *)(0x47800000u + 0xC0) |= (1u << 3);   /* ← 关键补丁：adc_en = 1 */
> /* 读 0x4780004C：bit[15:0]=L, bit[31:16]=R；用 FIFO_STATUS bit23(DMIC_EMPTY) 门控读取 */
> ```
>
> **另外两条坑**：① I2S（`data_length=16`）取 32bit 字的**低 16 位**，写高半字会完全没声音；
> ② 别用 16 kHz（PDM CLK 1.024 MHz 在数据表死区）。
>
> 下面所有"AUD 没时钟 / 芯体不换能"的结论**均已作废**，完整过程见
> [`docs/dmic-findings.md`](docs/dmic-findings.md)，给上游的反馈见
> [`docs/beken-dmic-report.md`](docs/beken-dmic-report.md)。
>
### 7.2.1 DMIC 排查总表（2026-11-28 收尾，全部实测）

**环境**：SDK `release/v3.1.1.9`（HEAD `c3b560f`，2026-04-30 DAILY，[Gitee 镜像](https://gitee.com/bekencorp/bk_avdk_smp)）；
上游只有 `release/v3.0.1` / `release/v3.1.1` / `release/v4.0.1` 三个分支，**v4.0.1 只支持 BK7259**。
工具链 gcc-arm-none-eabi 10.3-2021.10。

| # | 检查项 | 实测结果 | 判定 |
|---|---|---|---|
| 1 | GPIO8/9 第二功能 | `mux8=3 mux9=3`（= DMIC1_CLK / DMIC1_DAT） | ✅ 复用生效 |
| 2 | `gpio_dev_map()` 返回值 | 8/9 均 0 | ✅ 没有 `GPIO_INTERNAL_USED` |
| 3 | GPIO8 pad 配置 | `cfg=0x48`（2func=1 out_dis=1），与能出波的 I2S 脚 GPIO40 `0x148` 同构 | ✅ pad 正常 |
| 4 | `AUD_CONFIG`(0x478000C0) | 32k `0x0000bb00`（apll_sel=1 dmic_en=1 cic=2 div=11）；16k `0x00017b00`；XTAL 源 `0x0000ba00` | ✅ 配置正确 |
| 5 | `AUD_CLK_CONTROL`(0x47800008) | bit0 两种极性都试：`0x1`（复位保持）与 `0x0`（释放） | ✅ 不是复位问题 |
| 6 | 时钟门控 `aud_cken`(SYS+0x30 bit30) | 可写、回读=1；`bk_pm_clock_ctrl(AUDIO,UP)`=0；power vote=0 | ✅ 门控已开 |
| 7 | 音频时钟源 `cksel_aud`(CLK_DIV1 bit25) | =1 → APLL；也试过 =0 → 26M | ✅ 两种源都试过 |
| 8 | `ana_reg5` bit13 `pwdaudpll` | =0（PLL 已上电），`ana_reg5=0x6c0f876c` | ✅ PLL 上电 |
| 9 | DMIC FIFO | 恒 `0x00A0F000`/`0x0080F000`（EMPTY+NEAR_EMPTY），`DMIC_FPORT` 恒 0 | ❌ 一个样点都没有 |
| 10 | **DTMF 发生器（纯内部数字）** | `dtmf_init/start=0`，FIFO 也恒空 | ❌ **AUD 数字块整体没跑** |
| 11 | CP 核对照 | CP 与 AP 读到同一套寄存器、同一状态（`CLK_EN=0xc7018094`）；CP 自己置位后依旧空 | ✅ 不是跨核权限 |
| 12 | CP 侧音频可编译性 | 缺 `aud_hal.c/h`；`uac_driver.c` 依赖 USB 组件；Kconfig 未 source audio | ❌ CP 音频是半成品 |
| 13 | SDK 升级 v4.0.1 | 只支持 bk7259；V2 驱动删掉 DMIC（`AUDIO_DMIC depends on AUD_DRIVER_V1`）；V1 与我们的版本功能一致 | ❌ 升级无用 |
| 14 | 官方 3.x example 是否有 DMIC | 全 SDK 只有我们开了 `AUDIO_DMIC=y`；唯一实现是 `onboard_dual_dmic_mic_stream`（被 `bk_voice_service` 用，默认 `CONFIG_ADK_ONBOARD_DUAL_DMIC_MIC_STREAM=n`） | ℹ️ 无现成示例 |
| 15 | 走官方 ADK 组件 | `onboard_dual_dmic_mic_stream_init()` **成功**；但 `audio_element_run()` 只到 `AEL_STATE_INIT(1)`，元素 `open` 回调没跑 → `AUD_CFG=0x00017901`，**bit9 dmic_en=0** | ⚠️ 调用方式问题（需 `audio_pipeline_run()`） |
| 16 | ADK 下单元素 pipeline | `audio_pipeline_link()` 只给"非链尾"建输出端口 → 单元素时 `get_output_port()` 返回 NULL，需自建 `ringbuf_port_init()` 并 `audio_element_set_output_port()` | ℹ️ API 用法 |
| 17 | 官方路径的复位位 | ADK 跑起来时 `AUD_CLK_CTRL=0x00000001`（soft_reset 仍按着）：`bk_aud_driver_init()` 在 `CONFIG_SOC_BK7236XX` 分支置位后没人清 | ⚠️ SDK 疑似遗漏 |

#### 官方 ADK 路径最终复测（pipeline_run + DMA，2026-11-28 收尾）

按官方用法把链路真正跑起来（`audio_pipeline_init/register/link` → 自建 ringbuf 输出端口 →
`audio_pipeline_run()`），实测：

| 试验 | 配置 | 结果 |
|---|---|---|
| A0 | 16 kHz，`pipeline_run` 后 `state=3(RUNNING)`、`AUD_CFG=0x00017b01`（**dmic_en=1**, div=23 → PDM CLK 1.024 MHz） | `filled=0`，FIFO `0x00a0f000`，`DPORT=0` |
| A | 32 kHz（`set_samp_rate` 生效，div 23→11 → PDM CLK **2.048 MHz**，在数据表 Standard Mode 内） | 仍然 `filled=0`、FIFO 空 |
| B | 32 kHz + 手动清 `AUD_CLK_CTRL` bit0（释放 soft_reset） | 仍然空（但 `FIFO_ST` 从 `0x00a0f000` 变 `0x0080f000`，说明复位位确实影响状态寄存器） |
| C | 请求 8 kHz | `set_samp_rate(8000)` 驱动**不支持**（只打 error，div 不变，仍是 2.048 MHz） |

**要点**：`audio_element_run()` 单独调用只会把元素停在 `AEL_STATE_INIT(1)`，元素的 `open`
回调（里面才 `bk_aud_dmic_start()`）不会执行 —— 必须用 `audio_pipeline_run()`。改用 pipeline 后
`dmic_en` 确实变 1，但 **FIFO/DMA 依旧一个样点都没有**。

另：驱动支持的采样率只有 `11025/12000/16000/22050/24000/32000/44100/48000`，
其中 16 kHz 对应 PDM CLK = **1.024 MHz，正好落在 LMD2718T 数据表的 900 kHz~1.3 MHz 死区**；
真正合规的档位是 32k(2.048M)/44.1k(2.822M)/48k(3.072M)。

**软件侧可写项已被逐一排除**（1~8、11）。剩下的只可能是芯片/SDK 组合问题，
即"AUD 数字块（ADC/DMIC/DTMF 共用）没有工作时钟"。

**万用表判定（2026-11-28，DMIC ON/OFF 交替固件下实测）**：

| 测点 | 读数 | 含义 |
|---|---|---|
| R7（DMIC_CLK / GPIO8） | **3 V（静止）** | `dmic_en=1`、div=11（应为 2.048 MHz）时仍无时钟 → **AUD 没把这根脚驱动起来** |
| R9（DMIC_DAT / GPIO9） | 1.6 V | ≈VDD/2，一个 50% 占空信号的平均值（说明万用表能测出"高频 50%"），但结合 CLK 静止 → 更可能是线悬空/半驱动 |

方法学补充：万用表 DC 档带宽远低于 MHz，量 2 MHz 方波得到的是平均值 ≈VDD/2 ≈1.6 V；
R9 的 1.6 V 恰好证明这个方法有效。因此 R7 的 3 V 是**可信的"无时钟"结论**，不是测量手段问题。

→ 结合"DTMF 也不出样点"，可以定论：**BK7258 的 AUD 数字块在本 SDK 下没有工作时钟**，
不是麦克风、不是接线、不是引脚复用、不是我们的调用方式。

**硬件侧（7.1 的结论仍成立）**：3.3V 正常、DMIC_CLK 均值 1.31V（占空比约 40%）、DATA 均值 1.49V、
DATA 密度随内部上下拉在 47%/51% 间变化（推挽但偏弱）；软件 PDM（408 kHz 位翻转）能读到
约 5% 的恒定密度偏移，但吹气/说话/拍手**毫无变化** → 芯体本身不换能（声孔堵塞或受热损伤）。

**下一步（按性价比）**：
1. 用 `audio_pipeline_run()` 重跑官方 ADK 路径，确认 `dmic_en` 变 1 后有没有数据（本轮最后一步）；
2. 找 Beken 支持要 BK7258 的 DMIC 官方 demo / 寄存器补丁；
3. 示波器量 GPIO8（DMIC 使能后是否真有 2.048 MHz 方波）；
4. 换麦复测声学响应（硬件侧，独立于上面所有软件结论）。

**下面这段是当天更早的分析，保留作过程记录：**

**下一步（固件已写好，就等烧录）：** 在 `bk_aud_dmic_start()` 之后把
`AUD_CLK_CONTROL` 清 0（并再补一次 1→0 复位脉冲做对照），然后重新下发采样率 + start，
再读 FIFO。固件里的 `[7]` 阶段就是这个试验，同时还临时打开 pad 输入位去统计
GPIO8/9 的跳变数（`in_en` 原本是 0，直接读 bit0 永远是 0，读不到东西）。

**未继续深挖，因为绕开它也能验证硬件**（见 7.3）。若后续要修，方向：查 APLL 锁定
状态、`sys_drv_aud_select_clock` 与 DMIC 时钟闸门，或换更新的 Armino 版本。

### 7.3 软件 PDM 解调的两个硬约束（重要经验）

1. **GPIO 寄存器翻转最快只有约 416kHz。**
   AON GPIO 寄存器（`0x44000400 + n*4`）在慢速总线上，一次读写上百个时钟周期，
   加 NOP 完全无效（k=0 与 k=18 都是 400kHz 量级）。**达不到 2.4MHz 典型值。**

2. **CLK 占空比必须落在 45~55%（数据表硬指标）。**
   读 DATA 与循环开销都落在 CLK 低相位，实测占空比只有 **40%**，麦克风随即输出
   恒定 idle 流（当时表现：密度范围 0~2，看起来像"麦克风死了"）。
   给高相位补 `HI_EXTRA_BLOCKS` 段 NOP 拉回 ~50% 后，比特流才恢复正常特征
   （密度范围 13~16）。**这是本次最容易误判的地方。**

3. **低频下的密度分辨能力有限**：样点比特数越少，密度分辨率越低
   （51 比特 -> 7% 噪声），短窗口统计无法区分"安静"与"有声音"。要看清声学调制，
   必须用长窗口（几万比特）或硬件 CIC 抽取（即 DMIC 外设）。

## 8. 文件清单

```
firmware/
├── README.md                 # 本文
├── kinecho_check/            # 完整 Armino 工程（ap/ + cp/ + partitions/），见 2.3
│   ├── ap/
│   │   ├── ap_main.c                    # 主程序：按键/录音/上传/长轮询/播放 状态机
│   │   ├── ke_audio.[ch]                # DMIC 录音、WAV 编解码、I2S 播放、提示音
│   │   ├── ke_voice.[ch]                # 语音播报：ADPCM 解码 + I2S 播放
│   │   ├── ke_voice_data.c              # 自动生成的语音素材（12 句 / 176 KB）
│   │   ├── ke_config.[ch]               # easyflash 配置区（magic/version/crc + 回读校验）
│   │   ├── ke_net.[ch]                  # Wi-Fi STA + 可中断的极简 HTTP 客户端
│   │   ├── ke_api.[ch]                  # 服务端 4 个接口 + 极小 JSON 取值
│   │   ├── ke_led.[ch]                  # WS2812B（DWT 精确时序）+ 灯效
│   │   ├── ke_keys.[ch]                 # 双键消抖 + 原始电平快读
│   │   ├── ke_wifi_shim.c               # 补 AP 侧 lwip 引用的 CP-only 符号
│   │   ├── kinecho_config.h             # ★ 唯一要改的文件：Wi-Fi/服务器/口令/引脚
│   │   └── config/bk7258_ap/config      # AP 侧 Kconfig（AUDIO_DMIC=I2S/WIFI=y 在这里）
│   ├── cp/
│   │   ├── cp_main.c                    # CPU1 入口：拉起 CPU1（改模板即可，一般不动）
│   │   └── config/bk7258/config         # CP 侧 Kconfig（32K 相关只在这里改，见 5.7）
│   └── partitions/bk7258/*.csv          # flash / ram 分区表
├── docs/
│   ├── dmic-findings.md      # DMIC/AUD 排查全记录（权威，含全部原始数据）
│   └── beken-dmic-report.md  # 给 Beken/FAE 的问题报告（可直接发）
├── probes/                   # 排查用探针固件（拷成 ap/ap_main.c 即可编）
│   ├── 1_regdiag_main.c      # 寄存器级自检 + 5 组 A/B
│   ├── 2_bisect_heartbeat_main.c  # 极简心跳（二分用）
│   └── 3_dmic_stream_main.c  # 官方 ADK stream 探针 + DMIC 开关交替（万用表用）
└── tools/
    ├── build.sh              # 同步仓库工程到 SDK + 编译（+ 烧录 / 只同步）
    ├── gen_voice.py          # 离线 TTS → 16 kHz → IMA ADPCM → ke_voice_data.c
    ├── cmd.py                # 串口发 CLI 命令（自动补 ap_cmd 前缀）
    ├── bk_flash.py           # BK7258 UART 烧录器（带解保护 + 时间戳日志）
    ├── bk_probe.py           # 只读诊断：读 flash、查状态寄存器、判断 8M/16M
    ├── cap.py                # 复位后第一时间抓串口（抢启动日志）
    └── mon.py                # 串口日志抓取
```
