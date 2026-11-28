// SPDX-License-Identifier: Apache-2.0
/*
 * KinEcho DMIC 排查固件：只做一件事 —— 让两颗 LMD2718T261-OA1 出 PDM 时钟 + FIFO 出数据
 *
 * 固件每 ~15 秒跑一轮同样的 5 步自检，每步打一行摘要，所以任何时刻接串口都能看到完整结论：
 *
 *   [1] 32 kHz / APLL   PDM CLK = 2.048 MHz（数据表 Standard Mode 1300~4800 kHz 内）
 *   [2] 16 kHz / APLL   PDM CLK = 1.024 MHz（正好落在数据表 900~1300 kHz 死区，做对照）
 *   [3] 32 kHz / XTAL   绕过 APLL 走 26M（判断是不是 APLL 没锁 → 没时钟）
 *   [4] 手动补门控      SYS aud_cken=1 + 重新 gpio_dev_map(GPIO8/9)，返回值和 mux 都打印
 *   [5] deinit 后单通道 L 重来一遍（排除两颗麦抢同一条 DATA）
 *
 * 摘要里的关键字段：
 *   ret 三个初始化返回值 / mux8 mux9 引脚第二功能选择（3 = DMIC1_CLK/DAT，0 = 没映射上）
 *   aud_cfg AUD_CONFIG 原值（bit9 = dmic_en）/ nz FIFO 10 次轮询里非空样本数
 *
 * 寄存器出处（SDK 源码可复核）：
 *   GPIO pad  : ap/middleware/soc/bk7258_ap/soc/gpio_struct.h  gpio_hw_t.gpio_num[n]
 *               bit0 input / bit1 output / bit2 in_en / bit3 out_dis(low active)
 *               bit4 pull_up / bit5 pull_en / bit6 2func_en
 *   GPIO 复用 : 同文件 system_gpio_func_mode_hw_t：每 8 个脚一个 32bit 寄存器、每脚 4bit
 *               （0:mode1 … 4:mode5），基址 SYS+0xC0
 *   SYS 时钟  : ap/include/soc/bk7258/reg_base.h SOC_SYS_REG_BASE=0x44010000；
 *               +0x30 的 bit30 = aud_cken（sys_struct.h）
 *   AUD       : ap/middleware/soc/bk7258_ap/soc/aud_reg.h（base 0x47800000）
 *               0x08 CLK_CTRL / 0x38 FIFO_STATUS / 0x4C DMIC_FIFO_PORT
 *               0xC0 AUD_CONFIG（[8]apll_sel [9]dmic_en [10:11]cic_sel [12:16]dig_mic_div）
 */
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <driver/gpio.h>
#include <driver/aud_dmic.h>
#include <driver/aud_common.h>
#include <driver/aud_dtmf.h>
#include <driver/i2s.h>
#include <modules/pm.h>

bk_err_t gpio_dev_map(gpio_id_t gpio_id, gpio_dev_t dev);
bk_err_t gpio_dev_unmap(gpio_id_t gpio_id);

#define TAG "DMICDIAG"

/* 1 = AP 只打一遍基线就静默（把串口让给 CP 侧日志做跨核对照） */
#define KE_AP_QUIET 0

#define KIN_DMIC_CLK 8
#define KIN_DMIC_DAT 9

/* ---- 裸寄存器 ---- */
#define GPIO_CFG(n)    (*(volatile uint32_t *)(0x44000400u + ((n) << 2)))
#define GPIO_MUX_W(n)  (*(volatile uint32_t *)(0x440100C0u + (((n) >> 3) << 2)))
#define GPIO_MUX(n)    ((GPIO_MUX_W(n) >> (((n) & 7) << 2)) & 0xFu)
#define SYS_CLK_EN     (*(volatile uint32_t *)0x44010030u)
#define SYS_CLK_DIV2   (*(volatile uint32_t *)0x44010024u)
#define AUD_REG(o)     (*(volatile uint32_t *)(0x47800000u + (o)))
#define SYS_ANA_REG5   (*(volatile uint32_t *)0x44010114u)  /* SOC_SYS_REG_BASE + 0x45*4 */
#define SYS_CLK_DIV1   (*(volatile uint32_t *)0x44010020u)  /* SOC_SYS_REG_BASE + 0x08*4 */
#define CKSEL_AUD_BIT  25u   /* sys_struct.h: cksel_aud = bit25（不是 13，13 是 cksel_uart1） */

#define A_CLK_CTRL     0x08u
#define A_FIFO_ST      0x38u
#define A_DMIC_FPORT   0x4Cu
#define A_CONFIG       0xC0u
#define A_GLOBAL_ST    0x0Cu

/* 在 1ms 内看 pad 输入位有没有在跳（每 200 次采样统计一次跳变数） */
static int pad_toggle(int n, int loops)
{
	int tog = 0, last = GPIO_CFG(n) & 1;
	for (int i = 0; i < loops; i++) {
		int v = GPIO_CFG(n) & 1;
		if (v != last) { tog++; last = v; }
	}
	return tog;
}

static int g_dump_detail = 1;

static void dump_pin(const char *tag, int n)
{
	uint32_t c = GPIO_CFG(n);
	BK_LOGI(TAG, "  %-5s GPIO%-2d cfg=0x%08x mux=%u  in_en=%u out_dis=%u pull_en=%u pull_up=%u 2func=%u\r\n",
	        tag, n, c, GPIO_MUX(n), (c >> 2) & 1, (c >> 3) & 1,
	        (c >> 5) & 1, (c >> 4) & 1, (c >> 6) & 1);
}

static void dump_aud(const char *tag)
{
	uint32_t cfg = AUD_REG(A_CONFIG);
	uint32_t st  = AUD_REG(A_FIFO_ST);
	BK_LOGI(TAG, "  %-5s AUD_CFG=0x%08x [apll_sel=%u dmic_en=%u cic_sel=%u dig_div=%u] AUD_CKEN=%u "
	             "FIFO_ST=0x%08x dmic_empty=%u\r\n",
	        tag, cfg, (cfg >> 8) & 1, (cfg >> 9) & 1, (cfg >> 10) & 3, (cfg >> 12) & 0x1F,
	        (SYS_CLK_EN >> 30) & 1, st, (st >> 23) & 1);
}

static void dump_all(const char *tag)
{
	if (!g_dump_detail) return;
	dump_pin(tag, KIN_DMIC_CLK);
	dump_pin(tag, KIN_DMIC_DAT);
	dump_pin(tag, 40);          /* 参考：I2S 的脚，没 init 时 mux 应为 0 */
	dump_aud(tag);
}

/* 轮询 FIFO，返回非空样本数；detail=1 时逐条打印 */
static int fifo_poll(const char *tag, int loops, int ms, int detail)
{
	uint32_t st = 0, d = 0;
	int nz = 0;
	for (int i = 0; i < loops; i++) {
		bk_aud_dmic_get_status(&st);
		bk_aud_dmic_get_fifo_data(&d);
		if (d) nz++;
		if (detail)
			BK_LOGI(TAG, "  %-4s[%2d] st=0x%08x data=0x%08x%s\r\n", tag, i, st, d,
			        d ? "" : "   <- 空");
		rtos_delay_milliseconds(ms);
	}
	return nz;
}

static void summary(int stage, uint32_t rate, aud_clk_t clk, bk_err_t r1, bk_err_t r2,
                    bk_err_t r3, int nz, int loops)
{
	uint32_t cfg = AUD_REG(A_CONFIG);
	BK_LOGI(TAG, "  >>> [%d] rate=%-5u clk=%-6s ret=%d,%d,%d  mux8=%u mux9=%u  "
	             "aud_cfg=0x%08x dmic_en=%u dig_div=%u  FIFO非空=%d/%d  %s\r\n",
	        stage, rate, clk == AUD_CLK_APLL ? "APLL" : "XTAL26",
	        r1, r2, r3, GPIO_MUX(KIN_DMIC_CLK), GPIO_MUX(KIN_DMIC_DAT),
	        cfg, (cfg >> 9) & 1, (cfg >> 12) & 0x1F, nz, loops,
	        nz ? "<<< 有数据!" : "FIFO 空");
}

/* 一轮 5 步自检 */
static void diagnose(aud_dmic_config_t *cfg)
{
	bk_err_t r1, r2, r3;
	int nz;

	/* [1] 干净重来一遍：32 kHz / APLL */
	BK_LOGI(TAG, "\r\n---- [1] 32kHz / APLL ----\r\n");
	bk_aud_dmic_stop();
	bk_aud_dmic_deinit();
	cfg->dmic_chl  = AUD_DMIC_CHL_LR;
	cfg->samp_rate = 32000;
	cfg->clk_src   = AUD_CLK_APLL;
	r1 = bk_aud_dmic_init(cfg);
	r2 = bk_aud_dmic_set_samp_rate(32000);
	r3 = bk_aud_dmic_start();
	dump_all("after");
	nz = fifo_poll("fifo", 10, 20, g_dump_detail);
	summary(1, 32000, AUD_CLK_APLL, r1, r2, r3, nz, 10);

	/* [2] 16 kHz：1.024MHz 落在数据表死区 */
	BK_LOGI(TAG, "---- [2] 16kHz / APLL（死区对照）----\r\n");
	bk_aud_dmic_stop();
	r1 = bk_aud_clk_config(AUD_CLK_APLL);
	r2 = bk_aud_dmic_set_samp_rate(16000);
	r3 = bk_aud_dmic_start();
	dump_all("after");
	nz = fifo_poll("fifo", 10, 20, 0);
	summary(2, 16000, AUD_CLK_APLL, r1, r2, r3, nz, 10);

	/* [3] 32 kHz / XTAL 26M：绕过 APLL */
	BK_LOGI(TAG, "---- [3] 32kHz / XTAL26M ----\r\n");
	bk_aud_dmic_stop();
	r1 = bk_aud_clk_config(AUD_CLK_XTAL);
	r2 = bk_aud_dmic_set_samp_rate(32000);
	r3 = bk_aud_dmic_start();
	dump_all("after");
	nz = fifo_poll("fifo", 10, 20, 0);
	summary(3, 32000, AUD_CLK_XTAL, r1, r2, r3, nz, 10);

	/* [4] 手动补门控：aud_cken + 重新映射引脚 */
	BK_LOGI(TAG, "---- [4] 强制 aud_cken=1 + 重新映射 GPIO8/9 ----\r\n");
	SYS_CLK_EN |= (1u << 30);
	bk_aud_dmic_stop();
	r1 = gpio_dev_unmap(KIN_DMIC_CLK);
	r2 = gpio_dev_unmap(KIN_DMIC_DAT);
	BK_LOGI(TAG, "  unmap8=%d unmap9=%d\r\n", r1, r2);
	r1 = gpio_dev_map(KIN_DMIC_CLK, GPIO_DEV_DMIC1_CLK);
	r2 = gpio_dev_map(KIN_DMIC_DAT, GPIO_DEV_DMIC1_DAT);
	BK_LOGI(TAG, "  map8=%d map9=%d\r\n", r1, r2);
	dump_all("map后");
	r3 = bk_aud_dmic_start();
	dump_all("start后");
	nz = fifo_poll("fix", 10, 20, 0);
	summary(4, 32000, AUD_CLK_APLL, r1, r2, r3, nz, 10);

	/* [5] deinit -> 单通道 L */
	BK_LOGI(TAG, "---- [5] deinit -> 单通道 L ----\r\n");
	bk_aud_dmic_stop();
	r1 = bk_aud_dmic_deinit();
	cfg->dmic_chl  = AUD_DMIC_CHL_L;
	cfg->samp_rate = 32000;
	cfg->clk_src   = AUD_CLK_APLL;
	r2 = bk_aud_dmic_init(cfg);
	r3 = bk_aud_dmic_start();
	nz = fifo_poll("L", 10, 20, 0);
	summary(5, 32000, AUD_CLK_APLL, r1, r2, r3, nz, 10);

	/* [6] 深度诊断：时钟门控 / 电源投票 / pad 回读 / I2S 对照组 */
	BK_LOGI(TAG, "---- [6] 深度诊断 ----\r\n");
	BK_LOGI(TAG, "  pm_clock_ctrl(AUDIO,UP)=%d  pm_vote(AUDP_AUDIO,ON)=%d\r\n",
	        bk_pm_clock_ctrl(PM_CLK_ID_AUDIO, PM_CLK_CTRL_PWR_UP),
	        bk_pm_module_vote_power_ctrl(PM_POWER_SUB_MODULE_NAME_AUDP_AUDIO, PM_POWER_MODULE_STATE_ON));
	SYS_CLK_EN |= (1u << 30);
	rtos_delay_milliseconds(2);
	BK_LOGI(TAG, "  SYS_CLK_EN=0x%08x aud_cken 回读=%u%s\r\n", SYS_CLK_EN, (SYS_CLK_EN >> 30) & 1,
	        ((SYS_CLK_EN >> 30) & 1) ? "" : "  <- 写不进去");
	BK_LOGI(TAG, "  AUD_CLK_CTRL=0x%08x AUD_GLOBAL_ST=0x%08x SYS_CLK_DIV2=0x%08x\r\n",
	        AUD_REG(A_CLK_CTRL), AUD_REG(A_GLOBAL_ST), SYS_CLK_DIV2);
	BK_LOGI(TAG, "  DMIC 使能状态下 pad 回跳：GPIO8(CLK)=%d/%d GPIO9(DAT)=%d/%d\r\n",
	        pad_toggle(KIN_DMIC_CLK, 20000), 20000, pad_toggle(KIN_DMIC_DAT, 20000), 20000);

	/* I2S 对照组：同一个 mailbox/时钟投票机制、已知能出波形的外设，比 pad 配置 */
	{
		bk_i2s_driver_init();
		i2s_config_t ic = DEFAULT_I2S_CONFIG();
		ic.samp_rate = I2S_SAMP_RATE_8000;
		bk_err_t ir = bk_i2s_init(I2S_GPIO_GROUP_1, &ic);
		if (ir == BK_OK) { bk_i2s_set_role(I2S_ROLE_MASTER); bk_i2s_enable(I2S_ENABLE); }
		BK_LOGI(TAG, "  I2S 对照 init=%d（GPIO40/41/43，已知能出波形）\r\n", ir);
		dump_pin("i2s", 40);
		dump_pin("i2s", 41);
		dump_pin("i2s", 43);
		dump_pin("dmic", KIN_DMIC_CLK);
	}

	/* [7] 关键试验：AUD_CLK_CONTROL bit0 = soft_reset（写 1 复位，需软件清零） */
	BK_LOGI(TAG, "---- [7] 释放 AUD soft_reset 试验（AUD_CLK_CTRL bit0）----\r\n");
	BK_LOGI(TAG, "  试验前 AUD_CLK_CTRL=0x%08x（bit0=1 表示模块还在复位）\r\n", AUD_REG(A_CLK_CTRL));

	/* A) 直接清零 -> 重新下发采样率 -> start */
	AUD_REG(A_CLK_CTRL) = 0x0;
	BK_LOGI(TAG, "  A) 写0 -> 回读 0x%08x\r\n", AUD_REG(A_CLK_CTRL));
	bk_aud_dmic_stop();
	BK_LOGI(TAG, "     set_rate=%d start=%d\r\n",
	        bk_aud_dmic_set_samp_rate(32000), bk_aud_dmic_start());
	dump_aud("A");
	nz = fifo_poll("A", 10, 20, g_dump_detail);
	BK_LOGI(TAG, "  >>> [7A] AUD_CLK_CTRL=0x%08x aud_cfg=0x%08x FIFO非空=%d/10 %s\r\n",
	        AUD_REG(A_CLK_CTRL), AUD_REG(A_CONFIG), nz, nz ? "<<< 有数据!" : "空");

	/* B) 脉冲复位 1 -> 0，再重配 */
	AUD_REG(A_CLK_CTRL) = 0x1;
	rtos_delay_milliseconds(1);
	AUD_REG(A_CLK_CTRL) = 0x0;
	bk_aud_dmic_stop();
	BK_LOGI(TAG, "  B) 脉冲复位后 set_rate=%d start=%d\r\n",
	        bk_aud_dmic_set_samp_rate(32000), bk_aud_dmic_start());
	nz = fifo_poll("B", 10, 20, 0);
	BK_LOGI(TAG, "  >>> [7B] AUD_CLK_CTRL=0x%08x aud_cfg=0x%08x FIFO非空=%d/10 %s\r\n",
	        AUD_REG(A_CLK_CTRL), AUD_REG(A_CONFIG), nz, nz ? "<<< 有数据!" : "空");

	/* [8] DTMF 发生器：AUD 数字块死活的独立判据（不依赖麦克风、不依赖 DMIC 引脚） */
	BK_LOGI(TAG, "---- [8] DTMF 发生器自测（判断 AUD 数字块有没有时钟）----\r\n");
	{
		aud_dtmf_config_t dc = DEFAULT_AUD_DTMF_CONFIG();
		uint32_t dst = 0, dd = 0;
		int dnz = 0;
		bk_err_t dr1 = bk_aud_dtmf_init(&dc);
		bk_err_t dr2 = bk_aud_dtmf_start();
		BK_LOGI(TAG, "  dtmf_init=%d dtmf_start=%d  AUD_CLK_CTRL=0x%08x\r\n",
		        dr1, dr2, AUD_REG(A_CLK_CTRL));
		for (int i = 0; i < 10; i++) {
			bk_aud_dtmf_get_status(&dst);
			bk_aud_dtmf_get_fifo_data(&dd);
			if (dd) dnz++;
			BK_LOGI(TAG, "  dtmf[%2d] st=0x%08x data=0x%08x%s\r\n", i, dst, dd,
			        dd ? "" : "   <- 空");
			rtos_delay_milliseconds(10);
		}
		BK_LOGI(TAG, "  >>> [8] DTMF FIFO 非空=%d/10 %s\r\n", dnz,
		        dnz ? "AUD 数字块是活的 -> 问题只在 DMIC 子路径"
		            : "AUD 数字块也死了 -> 时钟/复位在更底层");
	}

	/* [9] AUDPLL / 音频时钟选择：pwdaudpll=1 表示音频 PLL 还关着 */
	BK_LOGI(TAG, "---- [9] AUDPLL 与音频时钟选择 ----\r\n");
	BK_LOGI(TAG, "  ana_reg5=0x%08x pwdaudpll=%u（1=断电）  CLK_DIV_MODE1=0x%08x cksel_aud=%u\r\n",
	        SYS_ANA_REG5, (SYS_ANA_REG5 >> 13) & 1, SYS_CLK_DIV1, (SYS_CLK_DIV1 >> CKSEL_AUD_BIT) & 1);
	BK_LOGI(TAG, "  显式 bk_aud_clk_config(APLL)=%d，等 5ms\r\n", bk_aud_clk_config(AUD_CLK_APLL));
	rtos_delay_milliseconds(5);
	BK_LOGI(TAG, "  -> ana_reg5=0x%08x pwdaudpll=%u  CLK_DIV_MODE1=0x%08x\r\n",
	        SYS_ANA_REG5, (SYS_ANA_REG5 >> 13) & 1, SYS_CLK_DIV1);
	BK_LOGI(TAG, "  set_rate=%d start=%d\r\n",
	        bk_aud_dmic_set_samp_rate(32000), bk_aud_dmic_start());
	nz = fifo_poll("p9", 10, 20, 0);
	BK_LOGI(TAG, "  >>> [9] pwdaudpll=%u FIFO非空=%d/10 %s\r\n",
	        (SYS_ANA_REG5 >> 13) & 1, nz, nz ? "<<< 有数据!" : "空");

	/* 裸写 ana_reg5：清 pwdaudpll(bit13)，看模拟写通路到底通不通 */
	{
		uint32_t v0 = SYS_ANA_REG5;
		BK_LOGI(TAG, "  裸写 ana_reg5: 0x%08x -> 清 bit13 ...\r\n", v0);
		SYS_ANA_REG5 = v0 & ~(1u << 13);
		rtos_delay_milliseconds(5);
		BK_LOGI(TAG, "  回读 ana_reg5=0x%08x pwdaudpll=%u %s\r\n", SYS_ANA_REG5,
		        (SYS_ANA_REG5 >> 13) & 1,
		        ((SYS_ANA_REG5 >> 13) & 1) ? "(写不进去！模拟写通路被锁/无权限)"
		                                   : "(已上电)");
		/* cksel_aud 两种取值各测一次 */
		SYS_CLK_DIV1 |= (1u << CKSEL_AUD_BIT);   /* cksel_aud = 1 -> APLL */
		BK_LOGI(TAG, "  cksel_aud=1(APLL) set_rate=%d start=%d\r\n",
		        bk_aud_dmic_set_samp_rate(32000), bk_aud_dmic_start());
		nz = fifo_poll("ck1", 10, 20, 0);
		BK_LOGI(TAG, "  >>> [9b] cksel_aud=1 FIFO非空=%d/10 %s\r\n", nz, nz ? "<<< 有数据!" : "空");
		SYS_CLK_DIV1 &= ~(1u << CKSEL_AUD_BIT);  /* cksel_aud = 0 -> 26M */
		BK_LOGI(TAG, "  cksel_aud=0(26M) set_rate=%d start=%d\r\n",
		        bk_aud_dmic_set_samp_rate(32000), bk_aud_dmic_start());
		nz = fifo_poll("ck0", 10, 20, 0);
		BK_LOGI(TAG, "  >>> [9c] cksel_aud=0 FIFO非空=%d/10 %s\r\n", nz, nz ? "<<< 有数据!" : "空");
	}

	/* C) 临时打开 pad 输入，看 CLK/DAT 有没有在跳（in_en 原来是 0，读回来永远是 0） */
	GPIO_CFG(KIN_DMIC_CLK) |= (1u << 2);
	GPIO_CFG(KIN_DMIC_DAT) |= (1u << 2);
	BK_LOGI(TAG, "  C) pad 输入回跳：GPIO8(CLK)=%d/20000 GPIO9(DAT)=%d/20000  (cfg8=0x%08x)\r\n",
	        pad_toggle(KIN_DMIC_CLK, 20000), pad_toggle(KIN_DMIC_DAT, 20000),
	        GPIO_CFG(KIN_DMIC_CLK));
	GPIO_CFG(KIN_DMIC_CLK) &= ~(1u << 2);
	GPIO_CFG(KIN_DMIC_DAT) &= ~(1u << 2);
}

static void env_task(void *arg)
{
	aud_dmic_config_t cfg = DEFAULT_AUD_DMIC_CONFIG();
	uint32_t faddr = 0;

	BK_LOGI(TAG, "\r\n====================================================\r\n");
	BK_LOGI(TAG, "  DMIC 排查：GPIO8=CLK  GPIO9=DAT  2x LMD2718T261-OA1\r\n");
	BK_LOGI(TAG, "====================================================\r\n");

	bk_aud_dmic_get_fifo_addr(&faddr);
	BK_LOGI(TAG, "FIFO 端口地址 = 0x%08x（应为 0x4780004c）\r\n", faddr);
	BK_LOGI(TAG, "[0] 上电基线（任何 init 之前）\r\n");
	dump_pin("base", KIN_DMIC_CLK);
	dump_pin("base", KIN_DMIC_DAT);
	dump_pin("base", 40);
	dump_aud("base");
	BK_LOGI(TAG, "  SYS_CLK_DIV_MODE2=0x%08x（bit13 = DMIC 时钟二分频位）\r\n", SYS_CLK_DIV2);

#if KE_AP_QUIET
	BK_LOGI(TAG, "AP 静默：本次只看 CP 侧 CPAUDIO 日志\r\n");
	for (;;) rtos_delay_milliseconds(10000);
#endif

	for (int cycle = 0; ; cycle++) {
		BK_LOGI(TAG, "\r\n======== cycle %d ========\r\n", cycle);
		diagnose(&cfg);

		/* 常驻记录：每秒 8 个样本，吹气/拍手看 data 是否跳变 */
		BK_LOGI(TAG, "---- cycle %d 常驻轮询 5s ----\r\n", cycle);
		for (int sec = 0; sec < 5; sec++) {
			uint32_t st = 0, d = 0, v[8];
			int nz = 0;
			for (int i = 0; i < 8; i++) {
				bk_aud_dmic_get_status(&st);
				bk_aud_dmic_get_fifo_data(&d);
				v[i] = d;
				if (d) nz++;
				rtos_delay_milliseconds(20);
			}
			BK_LOGI(TAG, "  [%2d] st=0x%08x nz=%d/8  %08x %08x %08x %08x %08x %08x %08x %08x\r\n",
			        sec, st, nz, v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7]);
		}
		g_dump_detail = 0;   /* 第 0 轮之后只打摘要，避免刷屏 */
	}
}

int main(void)
{
	bk_init();
	BK_LOGI(TAG, "dmic diag started\r\n");
	beken_thread_t th = NULL;
	rtos_create_thread(&th, BEKEN_DEFAULT_WORKER_PRIORITY, "dmicdiag",
	                   (beken_thread_function_t)env_task, 4096, 0);
	return 0;
}
