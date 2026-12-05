# DMIC / AUD 排查全记录（KinEcho 板 1，BK7258）

> 本文是**唯一权威记录**：所有实测数据、被排除的假设、疑点、以及"接下来还能怎么试"。
> 相关文档：`beken-dmic-report.md`（可直接发 FAE 的问题报告）、`../README.md` §7（历史结论）。

---

## 0. 一页结论（2026-11-28 晚修正——**DMIC 已经能出数据了**）

> **修正**：早前"整个 AUD 块没工作时钟"的判断是**错的**。探针 4（ADC 交叉验证）证明
> AUD 是活的，DMIC 只是缺一个**共享 CIC/ADC 引擎使能位**。

- **根因**：`AUD_CONFIG.bit3 (adc_en)` 必须为 1。DMIC 与模拟 ADC 共用 CIC/抽取链，
  只 `dmic_en=1`（`bk_aud_dmic_init()` 的默认行为）时 `adc_en=0` → 整条数字链不跑
  → FIFO 空、GPIO8 无时钟。一旦把 `adc_en` 置 1（或先 `bk_aud_adc_init()/start()`），
  `AUD_DMIC_FPORT`（0x4780004C）**立刻开始出样点**：
  `0x0aa20a9e`、`0x25a024c0`、`0x06c40649` …（低 16 位 = L，高 16 位 = R）。
- **AUD 块本身正常**：`bk_aud_adc_init(16k/APLL)` + start 后 ADC 端口立即有数据
  （`0x12f42b36`、`0x51d2fa35`…），说明数字块时钟、APLL、门控全部没问题。
- **麦克风是好的**：真样点在本板实测有声学响应（安静 pp≈100，拍手 pp 上万），
  L/R 也确认接对（U7=3.3 V / U5=0 V）。`§5` 里"芯体不换能"的结论作废（测法缺陷）。
- **回放要低半字对齐**：BK7258 的 I2S（16 bit 数据）取 32 bit 字的**低 16 位**（§3.10）。
- **可用配方（最小集）**：
  ```c
  aud_dmic_config_t cfg = DEFAULT_AUD_DMIC_CONFIG();
  cfg.samp_rate = 32000; cfg.dmic_chl = AUD_DMIC_CHL_LR; cfg.clk_src = AUD_CLK_APLL;
  bk_aud_dmic_init(&cfg);
  bk_aud_dmic_start();
  *(volatile uint32_t *)(0x47800000u + 0xC0) |= (1u << 3);   /* AUD_CONFIG.adc_en = 1 ← 关键 */
  /* 之后读 0x4780004C：bit[15:0]=L, bit[31:16]=R；用 FIFO_STATUS bit23(DMIC_EMPTY) 门控读取 */
  ```
- **已被彻底排除**：引脚复用、pad 配置、门控位、电源/时钟投票、软复位、PLL、时钟源、
  采样率、单/双通道、跨核权限、调用方式、焊点/虚焊。

---

## 1. 环境

| 项 | 值 |
|---|---|
| SDK | `https://gitee.com/bekencorp/bk_avdk_smp`，分支 `release/v3.1.1.9`，HEAD `c3b560f3b972db7bf3883edaffa3b49060a865cd`（2026-04-30 DAILY） |
| 上游分支 | `release/v3.0.1` / `release/v3.1.1` / `release/v4.0.1`（`44d473e9`，2026-10-27） |
| 工具链 | `gcc-arm-none-eabi 10.3-2021.10`（系统 gcc13 编不过，`-mcmse` + newlib 行为） |
| 芯片/模组 | BK7258 / `LC-OPEN-BK7258-MOD`（8 MB flash，16 MB PSRAM） |
| 工程 | `firmware/kinecho_check`（`ap/` + `cp/` + `partitions/`），`tools/build.sh` 同步到 SDK 后编译 |
| 串口 | `/dev/ttyUSB0`，115200；烧录用 `firmware/tools/bk_flash.py`（需按 RST 进下载模式） |

### 1.1 关键配置（本板最终值）

| 配置 | AP | CP | 说明 |
|---|---|---|---|
| `CONFIG_AUDIO` | y | n（Kconfig 未 source audio） | CP 侧音频是半成品，见 §3.4 |
| `CONFIG_AUDIO_DMIC` | **y**（全 SDK 只有本工程开） | - | |
| `CONFIG_I2S` | y | n | 播放正常，是重要对照组 |
| `CONFIG_EXTERN_32K` | n | n | GPIO8/9 与 `32K_XO/XI` 复用，必须关 |
| `CONFIG_EXTERN_32K_PIN_MULT` | n | n | 数字引脚复用开关 |
| `CONFIG_LPO_MP_A_FORCE_USE_EXT32K` | n | **n（模板默认 y，已改）** | MP_A 时绕过 `EXTERN_32K` 直接返回 X32K |
| `CONFIG_LPO_SRC_26M32K` | n | n | 32K 走 ROSC |
| `CONFIG_BLUETOOTH_SUPPORT_LPO_ROSC` | - | **y（模板默认 n，已改）** | 告知 BLE 控制器 LPO 用 RC |
| `CONFIG_DEFAULT_LPO_SRC` | 2 | 2 | = `PM_LPO_SRC_ROSC` |
| `CONFIG_ROSC_CALIB_SW` | n | y | RC32K 软件校准 |

**32K 与 DMIC 争脚机制**（重要）：`GPIO_8 = 32K_XO / DMIC1_CLK`、`GPIO_9 = 32K_XI / DMIC1_DAT`
（`ap/middleware/soc/bk7258_ap/soc/gpio_map.h`）。若 `LPO_MP_A_FORCE_USE_EXT32K=y` 且芯片为 MP_A，
`bk_clk_32k_customer_config_get()` 返回 `PM_LPO_SRC_X32K`，随后
`sys_hal_config_32k_source_default()`（`cp|ap/.../sys_pm_hal.c`）会执行
`sys_ll_set_ana_reg5_en_xtall(1)` + 调 `itune_xtall`，即**打开外部 32K 晶振的模拟驱动**，
并把 buck 时钟切到外部 32K。这是**模拟域**开关，`EXTERN_32K_PIN_MULT=n` 拦不住。

---

## 2. 时间线（做了什么）

1. 归整固件目录为 `ap/` + `cp/` 双核工程，`build.sh` 一键同步 + 编译 + 打印配置核对。
2. 审计 AUD/DMIC/I2S/32K 配置，修掉 CP 侧两个 32K 风险项（见 1.1）。
3. 写寄存器级自检探针（`probes/1_regdiag_main.c`）：mux/pad/AUD_CONFIG/aud_cken/软复位/时钟源/PLL
   + FIFO 轮询，A/B 两组（32k/16k、APLL/XTAL、双/单通道、强制门控）。
4. 加 DTMF 发生器对照（纯内部数字）→ 也不出数据。
5. CP 核寄存器对照探针（`cp/cp_main.c`）→ 两核同一套寄存器同一状态。
6. 试官方 ADK 组件 `onboard_dual_dmic_mic_stream`（`probes/3_dmic_stream_main.c`）→
   修正两个 API 用法（见 §3.3），跑到 `AEL_STATE_RUNNING` + `dmic_en=1`，仍无数据。
7. 万用表判定：`R7(DMIC_CLK)` 恒定 3 V；`R9(DMIC_DAT)` 1.6 V（§4）。
8. 试升级 SDK `release/v4.0.1` → 只支持 BK7259，且 V2 驱动删掉 DMIC（§3.5）。

---

## 3. 实测数据（原始值）

### 3.1 引脚与 pad

```
[base] GPIO8  cfg=0x00000048 mux=0  in_en=0 out_dis=1 pull_en=0 2func=0   (init 前)
[after]GPIO8  cfg=0x00000048 mux=3  in_en=0 out_dis=1 pull_en=0 2func=1   (DMIC init 后)
[dmic] GPIO8  cfg=0x00000048 mux=3                                        (对照组)
[i2s]  GPIO40 cfg=0x00000148 mux=1  in_en=0 out_dis=1 2func=1            (已知能出波形的 I2S 脚)
[i2s]  GPIO41 cfg=0x00030148 mux=1
gpio_dev_map(8)=0 / gpio_dev_map(9)=0 / unmap 也 0
```
`mux=3` 对应 `gpio_map.h` 里 GPIO_8 的第 4 项 = `GPIO_DEV_DMIC1_CLK`（GPIO_9 同理 = `DMIC1_DAT`）。

### 3.2 AUD 寄存器

| 场景 | `AUD_CONFIG`(0x478000C0) | 解码 |
|---|---|---|
| 32 kHz / APLL | `0x0000BB00` | apll_sel=1, dmic_en=1, cic_sel=2(64), dig_mic_div=11 → PDM CLK 2.048 MHz |
| 16 kHz / APLL | `0x00017B00` | dig_mic_div=23 → PDM CLK 1.024 MHz（**落在 LMD2718T 数据表 900k~1.3MHz 死区**） |
| 32 kHz / XTAL | `0x0000BA00` | apll_sel=0 |
| +DTMF 使能 | `0x0000BB10` | dtmf_en=1 |
| 官方 ADK 16k | `0x00017B01` | +sample_rate_adc=1；**dmic_en=1** |
| ADK 改 32k | `0x0000BB01` | dig_mic_div 11 |
| DMIC 关 | `0x0000B901` | dmic_en=0 |

其它寄存器：
```
AUD_CLK_CONTROL(0x47800008) = 0x00000001（bit0 soft_reset 按着）或 0x00000000（手动释放）
AUD_FIFO_STATUS(0x47800038) = 0x00A0F000（DMIC_NEAR_EMPTY|DMIC_EMPTY） / 0x0080F000 / 0x00000000
AUD_DMIC_FPORT(0x4780004C)  = 0x00000000（恒 0）
AUD_GLOBAL_STATUS           = 0x00000000
SYS cpu_device_clk_enable(0x44010030) = 0xC7018094（bit30 aud_cken=1） / 0xC7008094
SYS cpu_clk_div_mode2(0x44010024)     = 0x05003800（bit13 = DMIC 时钟二分频位）
SYS cpu_clk_div_mode1(0x44010020)     = 0x03100037（bit25 cksel_aud=1 → APLL）
ana_reg5(0x44010114)        = 0x6C0F876C（bit13 pwdaudpll=0 → 音频 PLL 已上电）
```

### 3.3 官方 ADK 路径（`onboard_dual_dmic_mic_stream`）实测

```
[S3] stream_init -> 0x2801e880                      // 成功
[S4] 输出 ringbuf size = 1280，端口类型 = 1 (PORT_TYPE_RB)
[S6] register(mic) = 0 / [S6b] link("mic") = 0
[S7] ringbuf_port_init -> 0x2802a2c8 / audio_port_open = 0
[S8] output_port = 0x2802a2c8                       // 自建端口挂上去了
[S9] pipeline_run = 0, el state = 3(AEL_STATE_RUNNING)
[S9b] AUD_CLK_CTRL=0x00000001 AUD_CFG=0x00017B01(dmic_en=1) FIFO_ST=0x00A0F000 DPORT=0
[S10] filled=0（之后一直 0）
```

两个 API 坑（必须记）：
1. 只调 `audio_element_run()` → 状态停在 `AEL_STATE_INIT(1)`，元素的 `open`（内部才 `bk_aud_dmic_start()`）
   不执行 → `dmic_en` 一直为 0。**必须 `audio_pipeline_run()`**。
2. 单元素 pipeline 里 `audio_pipeline_link()` 不给链尾建输出端口 → `audio_element_get_output_port()`
   返回 NULL；要自己 `ringbuf_port_init()` + `audio_element_set_output_port()`。

驱动支持的采样率：`11025/12000/16000/22050/24000/32000/44100/48000`（**8000 不支持**，
`bk_aud_dmic_set_samp_rate` 对不支持的值只打 error、不改寄存器）。

### 3.4 CP 核对照

```
CP: CLK_EN=0xC7018094(bit30=1)  CLK_DIV1=0x03100037(cksel_aud=1)  ana_reg5=0x6C0F876C(pwdaudpll=0)
CP 读 AUD: CLK_CTRL=0x00000000  CFG=0x0000BB01  FIFO_ST=0x0080F000  DPORT=0
```
与 AP 读到**完全相同**的数值（同一套寄存器、同一份状态）。CP 显式 `aud_cken=1` +
`bk_pm_clock_ctrl(PM_CLK_ID_AUDIO, UP)` 后，AP 侧 FIFO 依旧空。

CP 侧音频为何不可用：`cp/middleware/soc/common/hal/` 只有 `aud_ll_macro_def.h`
（缺 `aud_hal.c/h`）；`cp/middleware/driver/CMakeLists.txt` 里 `uac_driver.c` 依赖 USB 组件；
`cp/middleware/driver/Kconfig` 未 `source` audio 的 Kconfig；`cp/components/bk_libs` 里
**没有任何音频符号**（只有 BT/PHY 预编译库）。强行 `CONFIG_AUDIO=y` 编译报
`aud_hal.h: No such file or directory`。

### 3.5 `release/v4.0.1`（升级路线）

- `ap/middleware/soc/` 与 `cp/middleware/soc/` 里**只有 `bk7259`** → BK7258 不再支持，编不了。
- 音频驱动拆成 V1/V2：`CONFIG_AUD_DRIVER_V2` 为默认，**V2 里没有 DMIC/DTMF**
  （`CONFIG_AUDIO_DMIC depends on AUD_DRIVER_V1`）。
- V1 的 `aud_dmic_driver.c` 与本版本**功能完全一致**（`diff --strip-trailing-cr` 只差空白与
  引脚 API：新分支用 `gpio_dev_map_by_func(GPIO_DEV_DMIC0_CLK/DAT)`）。

### 3.6 DTMF 对照（关键判据）

```
dtmf_init=0  dtmf_start=0
dtmf[0..9] st=0x0080F000 data=0x00000000  ← 全空
```
DTMF 是芯片内部纯数字发生器，不经 GPIO8/9、不经麦克风 → **AUD 数字块整体没跑**。

---

## 3.7 探针 4：ADC 交叉验证 → 发现根因（2026-11-28 晚）

思路：ADC 与 DMIC 共用同一个 AUD 数字块（同一个 CIC/抽取链、同一套 FIFO 控制器），
即使不接模拟麦克风，ADC 也会输出底噪样点。用它来判断"AUD 块到底跑没跑"。

```
base    CFG=0x00000000 [adc_en=0 dmic_en=0] CLKCTRL=0x00000000 FST=0x00000000

[1] bk_aud_adc_init(16k/APLL)=0  start=0
    adc_on CFG=0x00000129 [adc_en=1 dmic_en=0 apll_sel=1] FST=0x0080300C
    ADC_PORT: 0x12f42b36 / 0x51d2fa35 / 0x61e30762 / 0x3aed109d / 0x03fe23be …
    >>> ADC 非0样点=9/10   AUD 数字块是活的！

[2] ADC 保持开启，同时 bk_aud_dmic_init(32k)=0  dmic_start=0
    both_on CFG=0x0000bb29 [adc_en=1 dmic_en=1 cic=2 div=11]   ← div=11 → PDM CLK 2.048 MHz
    DMIC_PORT: 0x0aa20a9e / 0x25a024c0 / 0x06c40649 / 0xfffd0001 …
    >>> DMIC 非0=8/10   ← **DMIC 出数据了！**

[3] 强制 CFG.bit3(adc_en)=1 后继续读
    DMIC_PORT: 0xfffd0001 / 0xfffc0002 / 0xfe72fc43 / 0x0133ff66 …
```

样点格式：`低 16 位 = L 通道，高 16 位 = R 通道`（`aud_reg.h`: `reg2dmic_l_di` / `reg2dmic_r_di`）。

**结论**：DMIC 数据通路可用，工作条件是「`dmic_en=1` **且** `adc_en=1`」。
之前所有"没数据"的现象（FIFO 空、GPIO8 恒定 3 V、DTMF 空、ADK pipeline filled=0）
都发生在 `adc_en=0` 的状态下。

**待确认**：DTMF 是否也只差同一个使能位（探针 4 未复测 DTMF）。

### 3.8 探针 5：最小条件 + 声学响应（2026-11-28 晚，**DMIC 通了且能收声音**）

最小条件试验（不调 ADC 驱动，只手工把 `AUD_CONFIG.bit3` 置 1）：

```
[1] bk_aud_dmic_init(32k)=0, dmic_start=0
    CFG=0x0000BB00 (adc_en=0)  FST=0x00A0F000  PORT=0x00000000   ← 没数据
[2] 手工置 AUD_CONFIG.bit3(adc_en)=1
    port[0..2]=0  ← 约 30ms 后开始出数
    port[3]=0x08B909AE  (L=0x09AE=2478, R=0x08B9=2233)
    port[4]=0x28FA2933  (L=0x2933=10547, R=0x28FA=10490)   ← 上电瞬态
    port[5]=0x0B0A0A32
    port[6]=0xFFFC0001  (L=1, R=-4)                        ← 稳定后的静音
```

**结论：最小条件就是 `AUD_CONFIG.bit3 (adc_en) = 1`**，不需要 ADC 驱动、不需要模拟麦克风。

声学响应（每 0.25 s 统计一次 L/R 通道，n≈225000 次端口读取/窗）：

```
[145] L: min=-277 max=-160 rms=218 | R: min=-79 max=54  rms= 20
[148] L: min=-430 max=-134 rms=230 | R: min=-116 max=117 rms= 26
[149] L: min=-1083 max=-360 rms=796 | R: min=-571 max=50  rms=349   ← 有声音
[155] L: min=-722 max=-87  rms=388 | R: min=-246 max=305 rms= 33   ← 有声音
[158] L: min=-1268 max=-105 rms=973 | R: min=-153 max=130 rms= 64   ← 有声音
[159] L: min=-2085 max=1856 rms=757 | R: min=-733 max=-12 rms=325  ← 有声音
```

**L 通道 rms 在 60~970 之间起伏，min/max 摆幅到 ±2000** → 麦克风**有真实的声学响应**。

**更完整的受控抓取（60 s，每 0.25 s 一窗，按 2 s 分桶取最大峰峰值）**：

| 时间桶 | L 通道 max 峰峰值 | R 通道 max 峰峰值 | 判读 |
|---|---|---|---|
| win2~3 | **3639 / 3919** | 0 | 明显声音 |
| win16~19 | 549 / 354 / 571 / 746 | 0 | 轻微 |
| **win21~25** | **25644 / 25681 / 25660 / 25434 / 24320** | 0~186 | **接近满幅的巨响** |
| 其余 | 45~418 | 0 | 静音/底噪 |

两个重要观察：

1. **麦克风确实能收声音**，动态范围很大（从底噪几十 LSB 到 25000+ LSB）。"芯体不换能"彻底作废。
2. ~~R 通道恒为 0（两颗麦可能都接成 L）~~ → **推翻**。用正确的统计脚本重算原始数据：

   | 抓取 | L pp 中位 / 最大 | R pp 中位 / 最大 |
   |---|---|---|
   | 60 s（含大动作） | 126 / **25681** | 122 / **24984** |
   | 40 s（放歌） | 57 / 2965 | 51 / 3165 |
   | 40 s（安静） | 75 / 281 | 74 / 269 |

   **两个通道的交流成分几乎一样**，大动作时同起同落；差别只在直流偏置
   （L ≈ -210 LSB，R ≈ -5 LSB）。→ **两颗麦都在工作，L/R 没接错，不需要去量 Pin2**。
   （早前"R 恒为 0"是我 awk 里字段取错了，已修正。）

**L/R 实测（2026-11-28 晚，用户量测）**：U7 Pin2 = **3.3 V**、U5 Pin2 = **0 V**
→ 一颗当 R、一颗当 L，**接法正确**，不存在双麦抢线。与上面"两通道交流成分相当"的数据一致。

3. 现在唯一的问题变成**灵敏度/激励强度**：安静时两通道 pp 只有 50~130 LSB（≈0.3% FS），
   放歌时也只有几百~3000 —— 需要把音源贴近（5~10 cm）+ 大音量再测，
   才能判断现有麦的灵敏度是否够用（不排除声孔部分堵塞）。


（之前用软件 PDM 得出"芯体不换能"的结论，问题出在 10 ms 窗口把语音频段平均掉了，见 §5 的方法学说明。）

**待确认**：DTMF 是否也只差同一个使能位（探针 4 未复测 DTMF）。

## 3.9 探针 6：录音→喇叭回放闭环（2026-11-28 晚）

固件：`probes/6_dmic_record_play_main.c`
- DMIC 32 kHz + `AUD_CONFIG.bit3(adc_en)=1`
- 录 1 秒（32000 样点，取 L 通道；**用 FIFO 的 `DMIC_EMPTY(bit23)` 门控读取**，
  非空才读一个，天然按 32 kHz 节拍，避免读到一堆 0）
- 立刻用 I2S（GPIO40/41/43 + P19 功放）以 32 kHz 回放，循环往复

实测（每轮都恰好录满 32000 样点，说明节拍正确）：

```
AUD_CFG=0x0000BB08 (adc_en=1 dmic_en=1)
[ 1] 录到 32000 样点 min=-365  max=-88  mean=-223 AC-rms=31  pp=277
[ 3] 录到 32000 样点 min=-1727 max=1057 mean=-551 AC-rms=567 pp=2784
[ 4] 录到 32000 样点 min=-986  max=652  mean=-128 AC-rms=326 pp=1638
[14] 录到 32000 样点 min=-1044 max=426  mean=-217 AC-rms=208 pp=1470
```

`mean ≈ -220`（L 通道直流偏置），AC-rms 随环境声音在 20~570 之间变化 → 波形是真实音频。
剩下的判断交给耳朵：喇叭里能听到录下来的那 1 秒就说明端到端通了。

## 3.10 探针 7/8：回放"很响但听不清" → I2S 数据对齐（2026-11-28 收尾）

探针 6 能出声，但**很响、听不清**。原因是我写数据时溢出：

```c
int32_t v = s_buf[i] << 8;      // 样点左移 8 位
uint32_t d = (uint16_t)v;       // 又截断成 16 位 → |样点| > 127 全部溢出成垃圾
```
等效于"只有 8 bit 有效位 + 大幅值畸形"。

对齐试验（`probes/7` 与 `probes/8` 只差打包方式）：

| 打包方式 | 结果 |
|---|---|
| `((uint32_t)(uint16_t)s) << 16`（**高半字**） | **完全没声音**（440 Hz 自检音也听不到） |
| `(uint32_t)(uint16_t)s`（**低半字**） | **有声音**，440 Hz 自检音干净，拍手回放也能听出来 |

→ **BK7258 的 I2S（`data_length=16`，`DEFAULT_I2S_CONFIG()`）取 32 bit FIFO 字的低 16 位。**
配合 `probes/8` 里的"去直流 + 8 倍增益（带饱和）"，回放就正常了。

`probes/8_dmic_play_lowhalf_main.c` 实测：
```
i2s_init=0  dmic_init=0 start=0  AUD_CFG=0x0000BB08 (adc_en=1 dmic_en=1)
先放 0.4s 440Hz 自检音 → 干净
[ 1] 录 32000 样点 直流=-218 原始pp= 104 增益后峰值= 448
[ 4] 录 32000 样点 直流=-205 原始pp=1679 增益后峰值= 7120
[ 5] 录 32000 样点 直流=  12 原始pp=2368 增益后峰值=10960
```

**听感确认（2026-11-28 收尾）**：440 Hz 自检音干净；拍手/说话的回放"比较清楚"。
→ **DMIC 录音链路端到端可用**（32 kHz、L/R 双通道、软件直接读端口）。

## 4. 万用表实测（DMIC 每 15 s 开/关交替固件下）

| 测点 | 读数 | 解读 |
|---|---|---|
| **R7（DMIC_CLK / GPIO8）** | **3 V 恒定** | `dmic_en=1`、div=11（应为 2.048 MHz）时**无波形** |
| R9（DMIC_DAT / GPIO9） | 1.6 V | ≈VDD/2；万用表带宽远低于 MHz，量到的是平均值 |
| 3.3V（麦供电 C9） | 3.27 V | 供电正常 |

**方法学论证**：R9 的 1.6 V 证明"该万用表能把 2 MHz、50% 占空信号正确读成 VDD/2"，
所以 R7 的 3 V 是可信的"无时钟"，不是测量手段问题。
（历史数据：软件 bit-bang 408 kHz 时 R7 = 1.31 V = 40% 占空方波的平均值，
R9 = 1.49 V；说明这两根线**电气通且能传信号**。）

---

## 5. 声学侧（与软件问题独立）

| 刺激 | 软件 PDM 密度 RMS | 峰值 |
|---|---|---|
| 安静 | 242 | 500 |
| 大声说话 | 264 | 532 |
| 拍手 | 266 | 521 |
| 近距离用力吹气 | 215 | 615 |

**无差别** → 当时判为"芯体不换能（声孔 0.5 mm 堵塞 / 振膜受热损伤）"。
**但已作废**：§3.8 用硬件 DMIC 路径复测，麦克风有明确声学响应。
回头看这套软件 PDM 测法的缺陷：10 ms 窗口（≈44 Hz 低通）把 300~3400 Hz 语音全平均掉了，
吹气的准直流分量又撞上麦克风休眠/时钟占空比问题 —— 所以"没响应"是**测法**造成的。

软件 PDM 的三条硬约束（当时的经验，换思路时要注意）：
1. GPIO 寄存器翻转最快约 416 kHz（AON GPIO 在慢速总线上，NOP 无效）；
2. CLK 占空比必须 45~55%（实测 40% 时麦输出恒定 idle 流）；
3. 短窗口统计噪声大，长窗口（几千比特）才有分辨率，但长窗口又会把 300~3400 Hz 的人声平均掉。

---

## 6. 疑点清单（给 SDK/FAE 的线索）

1. `bk_aud_driver_init()`（`ap/middleware/driver/audio/aud/aud_common_driver.c`）在
   `CONFIG_SOC_BK7236XX` 分支里 `aud_hal_set_clk_control_soft_reset(1)`，**init/start 全路径无人清 0**
   （只有 `deinit` 做 `0→1→0` 脉冲）。官方 ADK 运行期实测 `AUD_CLK_CTRL=0x1`。
2. ~~`AUD_CONFIG.bit3 (adc_en)` 在纯 DMIC 场景下始终为 0；DMIC 与 ADC 是否共享 CIC/抽取链的时钟？~~
   **已证实**：就是它。`bk_aud_dmic_init()` 不置 `adc_en`，导致数字链不跑。
   建议 SDK 在 DMIC 路径里一并置位，或在文档里写清楚。
3. `AUD_CLK_CONTROL.bit1 (adc_clk_gate)` 语义在 `aud_ll_macro_def.h` 里是反的
   （"0x0: 使能 apb clock gate"）——DMIC 路径从没碰过这一位。
4. `PM_CLK_ID_AUDIO` 的时钟投票走 mailbox 到 CP；CP 侧 `sys_hal_clk_pwr_ctrl()` 按
   `dev` 索引直接置位（`dev>=CLK_PWR_ID_H264` 走另一寄存器）——AUDIO=30 的映射是否正确？
5. 是否有 AUDP 电源域（`PM_POWER_SUB_MODULE_NAME_AUDP_AUDIO`）之外的模拟/DCO 使能要求？
6. 32K 模拟晶振驱动的 `ana_reg5.en_xtall` 是否仍有残留（我们已关 `FORCE_USE_EXT32K`）。

---

## 7. 下一步可选思路（按性价比排序）

| # | 思路 | 做法 | 成本 | 能回答什么 |
|---|---|---|---|---|
| A | ~~ADC 子块对照~~ | **已完成（探针 4）**：ADC 有数据 → AUD 块是活的 | - | 结论已出 |
| B | ~~打开 ADC 引擎再测 DMIC~~ | **已完成（探针 4）**：`adc_en=1` 后 DMIC 立刻出样点 | - | 结论已出：这就是根因 |
| C | **I2S RX 绕路** | `GPIO_8` 可复用为 `I2S1_DIN`；用 I2S 的 BCLK（GPIO40/41 飞线）当 PDM CLK，I2S RX 采 DATA | 需飞线 + 固件 | 完全绕开 AUD 外设，能否拿到 PDM 比特流 |
| D | **软件 PDM + 喇叭回放** | 用已可用的 I2S 播放把软件解调的 PCM 放出来，人耳判断有无声音 | 1 次烧录 | 比看数字更直观地验证声学通路（配合换麦） |
| E | **发工单** | `beken-dmic-report.md` | 邮件 | 拿到缺失寄存器/官方 demo |
| F | **换麦复测** | 换 U5/U7（C5373237），焊接前用高温胶带封声孔 | 硬件 | 声学通路是否恢复（独立于 AUD 问题） |
| G | **示波器/逻辑分析仪** | 直接看 GPIO8 有无 2 MHz 方波（万用表已间接证明没有，但可以看占空比/幅度） | 需仪器 | 确认时钟是否真的不存在 |

---

## 8. 复现方法

```bash
# 1) 同步 + 编译（会打印 CP/AP 两侧 32K/DMIC 配置核对行）
firmware/tools/build.sh

# 2) 烧录（需按板上 RST 进下载模式）
firmware/tools/build.sh flash

# 3) 抓串口（复位后立刻attach，能抓到启动前几行）
python3 firmware/tools/cap.py 30 /tmp/boot.log
```

探针固件（`firmware/probes/`，拷到 `firmware/kinecho_check/ap/ap_main.c` 即可编译）：

| 文件 | 作用 |
|---|---|
| `1_regdiag_main.c` | 寄存器级自检 + 5 组 A/B（32k/16k、APLL/XTAL、双/单通道、强制门控、DTMF） |
| `2_bisect_heartbeat_main.c` | 极简心跳（判断配置是否打死 AP） |
| `3_dmic_stream_main.c` | 官方 ADK stream 探针 + DMIC 每 15 s 开/关交替（万用表用） |
