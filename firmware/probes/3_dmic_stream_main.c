// SPDX-License-Identifier: Apache-2.0
/*
 * DMIC stream 探针（走官方 audio_pipeline 流程）
 *
 * 上一轮结论：`onboard_dual_dmic_mic_stream_init()` 其实**成功了**（返回了 element 指针），
 * 但 `audio_element_get_output_port()` 是 NULL —— 因为在这个 ADK 里，元素的输出端口是
 * **由 `audio_pipeline_link()` 创建并挂上去的**（audio_pipeline.c: 创建 ringbuf port 后
 * audio_element_set_output_port()），必须走 pipeline 才能拿到可读端口。
 *
 * 所以这一版照官方 pipeline 用法来：
 *   pipeline_init -> register(mic,"mic") -> link({"mic"}) -> run
 *   -> get_output_port(mic) -> audio_port_get_filled_size() / audio_port_read()
 *
 * 关键观测：
 *   - filled 一直 0  → element 根本没产出数据（DMIC 侧没样点）
 *   - filled 有值、data 全 0 → 有帧但内容是 0（FIFO 空转）
 *   - min/max 随吹气变化 → 通了
 */
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <components/bk_audio/audio_streams/onboard_dual_dmic_mic_stream.h>
#include <components/bk_audio/audio_pipeline/audio_element.h>
#include <components/bk_audio/audio_pipeline/audio_pipeline.h>
#include <components/bk_audio/audio_pipeline/audio_port.h>
#include <components/bk_audio/audio_pipeline/rb_port.h>
#include <media_service.h>
#include <driver/aud_dmic.h>

#define TAG "DMICSTREAM"

#define AUD_REG(o)  (*(volatile uint32_t *)(0x47800000u + (o)))
#define A_CLK_CTRL  0x08u
#define A_FIFO_ST   0x38u
#define A_CONFIG    0xC0u
#define A_DPORT     0x4Cu

static void hb_task(void *arg)
{
	for (int i = 0; ; i++) {
		BK_LOGI(TAG, "[HB %d] alive uptime=%u ms\r\n", i, rtos_get_time());
		rtos_delay_milliseconds(1000);
	}
}

static void probe_task(void *arg)
{
	BK_LOGI(TAG, "[S2] media_service_init = %d\r\n", media_service_init());

	onboard_dual_dmic_mic_stream_cfg_t cfg = DEFAULT_ONBOARD_DUAL_DMIC_STREAM_CONFIG();
	cfg.adc_cfg.sample_rate = 16000;
	cfg.adc_cfg.chl_num     = 1;
	cfg.adc_cfg.bits        = 16;
	cfg.adc_cfg.clk_src     = AUD_CLK_APLL;
	cfg.frame_size          = 640;
	cfg.out_block_size      = 640;
	cfg.out_block_num       = 2;
	cfg.dual_dmic           = 1;
	cfg.dual_dmic_sgl_out   = 0;
	cfg.dmic_data_shift     = 0;

	audio_element_handle_t mic = onboard_dual_dmic_mic_stream_init(&cfg);
	BK_LOGI(TAG, "[S3] stream_init -> %p\r\n", mic);
	if (mic == NULL) {
		for (;;) rtos_delay_milliseconds(5000);
	}
	BK_LOGI(TAG, "[S4] 输出 ringbuf size = %d，端口类型 = %d\r\n",
	        audio_element_get_output_ringbuf_size(mic), audio_element_get_output_port_type(mic));

	audio_pipeline_cfg_t pcfg = DEFAULT_AUDIO_PIPELINE_CONFIG();
	audio_pipeline_handle_t pipe = audio_pipeline_init(&pcfg);
	BK_LOGI(TAG, "[S5] pipeline_init -> %p\r\n", pipe);
	if (pipe == NULL) {
		for (;;) rtos_delay_milliseconds(5000);
	}

	/* 关键：单元素 link 不会建输出端口，所以自己建一个挂上去；
	 * 然后必须用 audio_pipeline_run()（= audio_element_run + pipeline_resume），
	 * 因为 audio_element_run() 只会把状态停在 AEL_STATE_INIT(1)，
	 * 元素的 open 回调（里面才调 bk_aud_dmic_start()）根本不会执行 ——
	 * 上一轮实测 AUD_CFG=0x00017901（bit9 dmic_en = 0）就是这个原因。 */
	bk_err_t r;
	r = audio_pipeline_register(pipe, mic, "mic");
	BK_LOGI(TAG, "[S6] register(mic) = %d\r\n", r);
	r = audio_pipeline_link(pipe, (const char *[]){"mic"}, 1);
	BK_LOGI(TAG, "[S6b] link(\"mic\") = %d\r\n", r);

	ringbuf_port_cfg_t rbcfg = RINGBUF_PORT_CFG_DEFAULT();
	rbcfg.ringbuf_size = 4096;
	audio_port_handle_t out = ringbuf_port_init(&rbcfg);
	BK_LOGI(TAG, "[S7] ringbuf_port_init -> %p\r\n", out);
	if (out == NULL) {
		for (;;) rtos_delay_milliseconds(5000);
	}
	BK_LOGI(TAG, "[S7b] audio_port_open = %d\r\n", audio_port_open(out));
	audio_element_set_output_port(mic, out);
	BK_LOGI(TAG, "[S8] output_port = %p\r\n", audio_element_get_output_port(mic));

	r = audio_pipeline_run(pipe);
	rtos_delay_milliseconds(100);
	BK_LOGI(TAG, "[S9] pipeline_run = %d, el state = %d(3=RUNNING)\r\n",
	        r, audio_element_get_state(mic));
	BK_LOGI(TAG, "[S9b] AUD_CLK_CTRL=0x%08x AUD_CFG=0x%08x(dmic_en=%u) FIFO_ST=0x%08x DPORT=0x%08x\r\n",
	        AUD_REG(A_CLK_CTRL), AUD_REG(A_CONFIG), (AUD_REG(A_CONFIG) >> 9) & 1,
	        AUD_REG(A_FIFO_ST), AUD_REG(A_DPORT));

	/* ---- 万用表 A/B 试验：每 15 秒在 DMIC 开/关之间切换 ----
	 * 目的：用万用表 DC 档量 GPIO8(DMIC_CLK)。
	 *   2.048MHz 方波、占空比 ~50% → 读数 ≈ VDD/2 ≈ 1.6V（万用表带宽远低于 2MHz，量到的是平均值）
	 *   DMIC 关闭 → 引脚静止 → 读数 ≈ 0V 或 3.3V
	 * 只要读数随下面的 ON/OFF 打印一起变，就证明"外设真的在驱动这根脚"。
	 */
	int16_t buf2[320];
	for (int phase = 0; ; phase++) {
		int on = (phase & 1) == 0;
		if (on) {
			bk_aud_dmic_set_samp_rate(32000);   /* div=11 -> PDM CLK 2.048MHz */
			bk_aud_dmic_start();
		} else {
			bk_aud_dmic_stop();
		}
		rtos_delay_milliseconds(20);
		BK_LOGI(TAG, "\r\n########## DMIC %s ##########\r\n", on ? "ON  (量 GPIO8：有 2.048MHz 时应 ≈1.6V)" : "OFF (量 GPIO8：应 ≈0V 或 3.3V 静止)");
		BK_LOGI(TAG, "          AUD_CFG=0x%08x dmic_en=%u div=%u  FIFO_ST=0x%08x DPORT=0x%08x\r\n",
		        AUD_REG(A_CONFIG), (AUD_REG(A_CONFIG) >> 9) & 1, (AUD_REG(A_CONFIG) >> 12) & 0x1F,
		        AUD_REG(A_FIFO_ST), AUD_REG(A_DPORT));

		for (int t = 0; t < 15; t++) {           /* 15 秒一档，每 5 秒报一次 filled */
			if (t % 5 == 0) {
				BK_LOGI(TAG, "  [%s] filled=%d  剩余 %ds\r\n",
				        on ? "ON " : "OFF", audio_port_get_filled_size(out), 15 - t);
			}
			audio_port_read(out, (char *)buf2, sizeof(buf2), 100);
			rtos_delay_milliseconds(1000);
		}
	}
}

int main(void)
{
	BK_LOGI(TAG, "[S0] main 进入\r\n");
	bk_init();
	BK_LOGI(TAG, "[S1] bk_init 完成\r\n");

	beken_thread_t th = NULL;
	rtos_create_thread(&th, BEKEN_DEFAULT_WORKER_PRIORITY, "hb",
	                   (beken_thread_function_t)hb_task, 2048, 0);
	rtos_create_thread(&th, BEKEN_DEFAULT_WORKER_PRIORITY, "probe",
	                   (beken_thread_function_t)probe_task, 4096, 0);
	return 0;
}
