# BK7258 DMIC 不好用？—— 已定位，是 SDK 少了一个使能位

> 结论：**DMIC 硬件和 SDK 驱动都没坏**，只是 `bk_aud_dmic_init()` 没有把
> 「共享 CIC/ADC 引擎」的使能位打开，导致 DMIC 数字链不跑 —— FIFO 永远空、
> `GPIO8(DMIC_CLK)` 上没有 PDM 时钟（我们量到恒定 3 V）。
>
> 实测环境：`bk_avdk_smp release/v3.1.1.9`（HEAD `c3b560f3`，2026-04-30 DAILY），
> 芯片 BK7258，两颗 LMD2718T261-OA1（GPIO8=DMIC1_CLK / GPIO9=DMIC1_DAT，L/R 一高一低）。

## 1. 现象

| 现象 | 说明 |
|---|---|
| `bk_aud_dmic_init()` / `start()` 都返回 0 | 看起来一切正常 |
| `AUD_CONFIG`(0x478000C0) 读回 `dmic_en=1`、`cic_sel=2`、`dig_mic_div` 正确 | 配置确实写进去了 |
| `aud_cken`（SYS+0x30 bit30）=1，`cksel_aud`=1(APLL)，`ana_reg5.pwdaudpll`=0（PLL 已上电） | 时钟门控都对 |
| **`AUD_FIFO_STATUS` 恒 `0x00A0F000`，`AUD_DMIC_FPORT` 恒 0** | 一个样点都没有 |
| **万用表量 DMIC_CLK：恒定 3 V（无波形）** | 引脚上确实没时钟 |
| **官方 `onboard_dual_dmic_mic_stream` 也拿不到数据**（pipeline RUNNING、`filled=0`） | 不是调用方式的问题 |

## 2. 根因（实测）

**DMIC 与模拟 ADC 共用同一条 CIC/抽取链**，`AUD_CONFIG.bit3 (adc_en)` 必须为 1。
`bk_aud_dmic_init()` 只置 `dmic_en`（bit9），`adc_en` 保持 0 → 数字链不跑。

我们做了一次交叉验证：**先初始化模拟 ADC**（`bk_aud_adc_init(16k)` + `start`），
ADC 端口立刻出数据（`0x12F42B36`…）→ 证明 AUD 数字块本身完全正常；
随后再 `bk_aud_dmic_init(32k)` + `start`，**DMIC 也立刻开始出样点**：

```
both_on CFG=0x0000BB29 [adc_en=1 dmic_en=1 cic_sel=2 dig_mic_div=11]  → PDM CLK 2.048 MHz
DMIC_PORT: 0x0AA20A9E / 0x25A024C0 / 0x06C40649 / …   （低 16 位 = L，高 16 位 = R）
```

最小复现（不初始化 ADC，只手工置位）同样成立：

```
[1] bk_aud_dmic_init(32k)=0, start=0 → CFG=0x0000BB00 (adc_en=0) → PORT 恒 0
[2] 手工 AUD_CONFIG |= (1<<3)       → 约 30 ms 后 PORT 开始出 0x08B909AE / 0x28FA2933 …
```

## 3. 规避方法（已验证）

```c
aud_dmic_config_t cfg = DEFAULT_AUD_DMIC_CONFIG();
cfg.samp_rate = 32000;          /* 16k 时 PDM CLK=1.024MHz 落在 LMD2718T 数据表死区，建议 32k */
cfg.dmic_chl  = AUD_DMIC_CHL_LR;
cfg.clk_src   = AUD_CLK_APLL;
bk_aud_dmic_init(&cfg);
bk_aud_dmic_start();

/* 关键补丁：打开共用的 CIC/ADC 引擎 */
*(volatile uint32_t *)(0x47800000u + 0xC0) |= (1u << 3);   /* AUD_CONFIG.adc_en = 1 */
```

读数据：
- 端口 `0x4780004C`：`bit[15:0] = L 通道`，`bit[31:16] = R 通道`（`aud_reg.h`: `reg2dmic_l_di`/`reg2dmic_r_di`）
- 用 `AUD_FIFO_STATUS`(0x47800038) 的 `DMIC_EMPTY`(bit23) 门控：非空才读，否则会读到一堆 0
- 32 kHz 下每秒正好 32000 个样点（已实测对齐）

## 4. 建议 SDK 侧修的地方

1. `bk_aud_dmic_init()`（`ap/middleware/driver/audio/aud/aud_dmic_driver.c`）里，除 `dmic_en` 外
   一并置 `AUD_CONFIG.adc_en`（或在 `bk_aud_dmic_start()` 里置），否则 DMIC 必然拿不到数据。
   至少在 `aud_dmic.h` 文档里说明这个隐含依赖。
2. `bk_aud_driver_init()` 在 `CONFIG_SOC_BK7236XX` 分支里执行
   `aud_hal_set_clk_control_soft_reset(1)` 之后**全流程无人清 0**（只有 `deinit` 做 `0→1→0` 脉冲），
   运行期实测 `AUD_CLK_CTRL=0x1`。请确认这是否也是遗漏。
3. `bk_aud_dmic_set_samp_rate()` 对不支持的采样率（如 8000）只打 error、不改寄存器，容易误判；
   建议返回错误码。
4. 文档/示例：`release/v3.1.1.9` 里没有任何 example 跑 DMIC（`CONFIG_AUDIO_DMIC` 全 SDK 默认 n，
   `CONFIG_ADK_ONBOARD_DUAL_DMIC_MIC_STREAM` 默认 n 且有上述缺陷），建议补一个能跑的参考工程。

## 5. 顺带记录（对别人也有用）

- **I2S 回放对齐**：`DEFAULT_I2S_CONFIG()`（`data_length=16`）取 32 bit FIFO 字的**低 16 位**。
  写成 `sample << 16`（高半字）会完全没声音。
- **不要**用 16 kHz 采样率配 LMD2718T：PDM CLK = 1.024 MHz，正好落在其数据表 900 kHz~1.3 MHz 死区；
  合规档位是 32k(2.048 MHz) / 44.1k(2.822 MHz) / 48k(3.072 MHz)。
- 完整排查过程（含所有寄存器值、万用表读数、被排除的假设）见 `dmic-findings.md`。
