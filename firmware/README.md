# KinEcho 固件开发与烧录笔记

> 这份文档是 2026-11-27 第一次给实物板子烧录时踩出来的经验，按「照着做就能复现」写的。
> 平台：Ubuntu 24.04 x86_64，模组：立创 `LC-OPEN-BK7258-MOD`（C55863540）。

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
export SDK_DIR=$HOME/armino/bk_avdk_smp
cd $SDK_DIR/projects/kinecho_check
make bk7258 \
  COMPILER_TOOLCHAIN_PATH=$HOME/armino/toolchain/gcc-arm-none-eabi-10.3-2021.10/bin
```

首次全量编译约 1~2 分钟（729 个 ninja 任务）。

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

### 2.3 新建工程

```bash
cd $SDK_DIR/projects
cp -a app kinecho_check && rm -rf kinecho_check/build
```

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

DMIC 驱动默认**不编译**，要把工程配置里打开：

```bash
# projects/<工程>/ap/config/bk7258_ap/config
CONFIG_AUDIO=y            # 默认已开
CONFIG_AUDIO_DMIC=y       # 需要手动开（原来是 "# CONFIG_AUDIO_DMIC is not set"）
```

验证是否编进固件：

```bash
nm -A --defined-only build/.../libs/*.a | grep bk_aud_dmic_init
```

`CONFIG_I2S=y` / `CONFIG_SPI=y` 默认已开。注意 `CONFIG_SPI_DMA=1`，所以 `spi_config_t`
里带 DMA 字段，初始化时要显式 `cfg.dma_mode = SPI_DMA_MODE_DISABLE`。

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

这是本次最花时间的坑，记录清楚避免重复踩：

| 检查 | 结果 |
|---|---|
| `bk_aud_dmic_init()` / `bk_aud_dmic_start()` 返回 | 都是 0（成功）|
| `AUD_AUDIO_CONFIG`(0x478000C0) | `apll_sel=1  dmic_en=1  cic_sel=2  dig_div=11或23` **配置全对** |
| FIFO 状态 | `0x00A0F000`（EMPTY + NEAR_EMPTY），入口恒空 |
| `AUD_DMIC_FPORT`(0x4780004C) | 裸读 200/400 次全为 `0x00000000` |
| DMA 搬运 | `non-zero=0/512`，也拿不到数据 |
| **万用表测 R7（DMIC 使能后）** | **恒定 3V** → **DMIC 根本没有输出时钟** |

配置位全部正确落地、DMIC 使能位置 1，但引脚上没有时钟——说明 APLL 未锁定，或
BK7258 上 DMIC 时钟输出还有未满足的闸门条件。同理，32kHz 采样率（对应 2.048MHz）
也一样。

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
├── kinecho_check/ap_main.c   # 焊接验证 demo 源码（放回 projects/kinecho_check/ap/ 即可编译）
└── tools/
    ├── bk_flash.py           # BK7258 UART 烧录器（带解保护 + 时间戳日志）
    └── bk_probe.py           # 只读诊断：读 flash、查状态寄存器、判断 8M/16M
```
