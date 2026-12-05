// SPDX-License-Identifier: Apache-2.0
/*
 * KinEcho 主程序：语音留言盒的全部交互都在这个文件里。
 *
 * 交互约定（无屏幕，纯盲操）：
 *   KEY1 按住 → 录音（红灯常亮），松手 → 上传（不改变灯）→ 提示音
 *   KEY2 拍一下 → 播放下一条没听的留言（绿灯常亮）；播放中再拍 → 切下一条
 *   没有新留言时拍 KEY2 → 重听最近一条
 *
 * 线程模型（刻意做简单，只有一个业务任务 + 一个灯效任务）：
 *   app_task：按键 → 录音/上传 → 长轮询 → 下载 → 播放，全部顺序执行；
 *             所有可能长时间阻塞的地方（收包、放音）都接受 abort 回调，
 *             按键能立刻打断，所以不需要多任务同步。
 *   led_task：20 ms 一拍，只读状态画灯。
 */
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <driver/gpio.h>

#include "kinecho_config.h"
#include "ke_config.h"
#include "ke_cli.h"
#include "ke_log.h"
#include "ke_setup.h"
#include "ke_led.h"
#include "ke_keys.h"
#include "ke_audio.h"
#include "ke_voice.h"
#include "ke_net.h"
#include "ke_api.h"

#define TAG "KINE"

#define KE_WAIT_SECONDS      20                     /* 长轮询挂起时间 */
#define KE_REC_MAX_SAMPLES   (KE_MIC_RATE * KE_REC_MAX_MS / 1000)
#define KE_REC_MIN_SAMPLES   (KE_MIC_RATE * KE_REC_MIN_MS / 1000)
#define KE_WAV_MAX_BYTES     (KE_AUDIO_RATE * KE_REC_MAX_MS / 1000 * 2 + 64)

/* ---------------------------------------------------------------- 全局状态 */

static int16_t *s_rec_pcm;      /* PSRAM：32 kHz 录音缓冲 */
static uint8_t *s_rec_wav;      /* PSRAM：16 kHz WAV 成品 */
static uint8_t *s_dl_buf;       /* PSRAM：下载下来的留言 WAV */
static int s_dl_len;            /* 已下载字节数 */
static int s_dl_id;             /* 已下载对应的消息 id，0 = 空 */

static ke_msg_t s_queue[KE_MAX_QUEUE];
static int s_queue_n;
static int s_cursor;            /* 已见过的最大 id，长轮询游标 */
static int s_last_played_id;    /* 上一次播过的 */
static int s_newest_id;         /* 服务端这个设备最新一条（不管听过没有） */

/* KEY2 长按 = 重播最新一条（不管听过没有） */
#define KE_KEY2_LONG_MS   800
static bool s_k2_waiting;       /* 已按下，正在等"短按 / 长按"判定 */
static uint32_t s_k2_press_ms;
/* 播放是"按住 KEY2"触发的：要等这根手指松开后，KEY2 才能再当"切歌"用，
 * 否则按下那一刻就会把自己的播放判成"被打断" */
static bool s_play_ignore_key2;

/* 双键同时按住的起始时刻（0 = 没在按）；用于进蓝牙配置模式 */
static uint32_t s_both_since;

static volatile bool s_play_cut_by_key2;
/* 开机时如果 KEY1 就是低电平（接线/极性不对、或轴卡住），
 * 绝不能直接开始录音——先要看到一次"松开"，之后才接受按下。 */
static bool s_key1_armed;

/* ---------------------------------------------------------------- 队列 */

static void refresh_idle_led(void);   /* 定义在下面，do_claim 里会用到 */

static bool queue_contains(int id)
{
	for (int i = 0; i < s_queue_n; i++) {
		if (s_queue[i].id == id) {
			return true;
		}
	}
	return false;
}

static void queue_remove(int id)
{
	int w = 0;
	for (int i = 0; i < s_queue_n; i++) {
		if (s_queue[i].id != id) {
			s_queue[w++] = s_queue[i];
		}
	}
	s_queue_n = w;
}

static bool queue_add(int id, int duration_ms, int size)
{
	if (id <= 0 || queue_contains(id) || s_queue_n >= KE_MAX_QUEUE) {
		return false;
	}
	s_queue[s_queue_n].id = id;
	s_queue[s_queue_n].duration_ms = duration_ms;
	s_queue[s_queue_n].size = size;
	s_queue_n++;
	return true;
}

/* ---------------------------------------------------------------- 中断回调 */

/* 录音/播放时被打断：KEY1 一律优先（要说话），KEY2 用来切歌。
 * 只有在"见过松开（armed）"之后才算数，否则引脚误读低电平会让长轮询
 * 每 40 ms 被自己打断一次，变成空转。 */
static bool s_key2_armed;
/* 阻塞期间（长轮询/播放）看到过的按下，回到主循环再补处理。
 * 没有这个锁存，"拍一下 KEY2"如果正好落在 20 s 长轮询里就会被吃掉。 */
static volatile bool s_tap_pending[KE_KEY_COUNT];

static int abort_on_key1(void)
{
	/* 串口排了配对请求时也让长轮询/下载提前返回，几十毫秒内就能执行 */
	if (ke_cli_claim_pending()) {
		return 1;
	}
	if (s_key1_armed && ke_key_raw_down(KE_KEY_1)) {
		s_tap_pending[KE_KEY_1] = true;
		return 1;
	}
	return 0;
}

static int abort_on_any_key(void)
{
	int hit = 0;
	if (ke_cli_claim_pending()) {
		return 1;
	}
	if (s_key1_armed && ke_key_raw_down(KE_KEY_1)) {
		s_tap_pending[KE_KEY_1] = true;
		hit = 1;
	}
	if (s_key2_armed && ke_key_raw_down(KE_KEY_2)) {
		s_tap_pending[KE_KEY_2] = true;
		if (!s_play_ignore_key2) {
			s_play_cut_by_key2 = true;
			hit = 1;
		}
	}
	return hit;
}

/* ---------------------------------------------------------------- 配对 */

/* 用串口给的配对码换设备令牌；成功就写进 easyflash。
 * 整个过程几十毫秒到一两秒，不用单独开任务，直接在 app_task 里顺序做。 */
static void do_claim(const char *code)
{
	KE_LOG("配对：用 %s 换设备令牌 …\r\n", code);

	if (!ke_net_wifi_online() && !ke_net_wifi_connect(20000)) {
		KE_LOG("配对失败：Wi-Fi 没连上（先 `kinecho wifi <ssid> <pass>`）\r\n");
		ke_led_flash_red();
		return;
	}

	char token[KE_CFG_TOK_LEN];
	if (ke_api_claim(code, token, sizeof(token)) != 0) {
		KE_LOG("配对失败：配对码可能已过期/已用过，网页上重新生成一个\r\n");
		ke_led_flash_red();
		return;
	}

	ke_config_set_token(token);
	if (!ke_config_save()) {
		/* 不阻断使用，但要大声说出来：下次重启就丢令牌了 */
		KE_LOG("！！配对成功但令牌没写进 flash，重启会丢\r\n");
	}
	ke_voice_say(KE_VOICE_PAIRED, abort_on_any_key);
	KE_LOG("配对完成：设备 %s 已就绪\r\n", ke_config()->device);

	s_newest_id = ke_api_latest_id();
	refresh_idle_led();
}

/* ---------------------------------------------------------------- 蓝牙配置 */

/* 进配网模式并等它结束；回来后把网络状态重新拉一遍 */
static void enter_setup(void)
{
	s_k2_waiting = false;
	s_play_ignore_key2 = false;

	KE_LOG("进入蓝牙配置模式（同时按住两个键 5 秒触发）\r\n");
	ke_led_set_state(KE_LED_SETUP);
	ke_voice_say(KE_VOICE_SETUP, abort_on_any_key);
	int rc = ke_setup_run();
	KE_LOG("蓝牙配置结束 rc=%d\r\n", rc);

	/* Wi-Fi/令牌可能变了，按新配置重走一次；连上后再把结果说出来 */
	if (ke_config()->ssid[0]) {
		ke_voice_say(KE_VOICE_NET_CONNECTING, abort_on_any_key);
	}
	ke_led_set_state(KE_LED_WIFI);
	bool net = ke_net_wifi_connect(20000);
	if (ke_config_claimed()) {
		ke_voice_say(net ? KE_VOICE_PAIRED : KE_VOICE_NET_FAIL, abort_on_any_key);
		if (net) {
			ke_voice_say(KE_VOICE_SAY, abort_on_any_key);   /* 滴声后说话的引导 */
		}
		s_newest_id = ke_api_latest_id();
		KE_LOG("蓝牙配置后已就绪：最新下行留言 #%d\r\n", s_newest_id);
	} else if (ke_config()->ssid[0]) {
		ke_voice_say(net ? KE_VOICE_NET_OK : KE_VOICE_NET_FAIL, abort_on_any_key);
	}
	refresh_idle_led();
}

/* ---------------------------------------------------------------- 录音上传 */

/* 录音；返回 true 表示用户要进蓝牙配置（双键长按）而不是说话 */
static bool on_key1_pressed(void)
{
	KE_LOG("KEY1 按下，开始录音\r\n");
	if (!ke_key_raw_down(KE_KEY_1)) {
		KE_LOG("按下瞬间读到高电平，忽略\r\n");
		return false;
	}
	/* 先给一声短促的"滴"：提示语里说的"滴声后说话"就是这个 */
	ke_audio_beep(KE_BEEP_REC);
	ke_led_set_state(KE_LED_REC);

	int n = ke_audio_record(s_rec_pcm, KE_REC_MAX_SAMPLES);
	if (n == KE_REC_SETUP) {
		KE_LOG("放弃这段录音，进蓝牙配置模式\r\n");
		return true;
	}
	int ms = n * 1000 / KE_MIC_RATE;
	KE_LOG("录音结束：%d 样点 / %d ms\r\n", n, ms);

	if (n < KE_REC_MIN_SAMPLES) {
		KE_LOG("太短，丢弃\r\n");
		ke_led_flash_green();
		return false;
	}

	int wav_len = ke_audio_encode_wav(s_rec_pcm, n, s_rec_wav, KE_WAV_MAX_BYTES);
	if (wav_len <= 0) {
		KE_LOG("WAV 编码失败 %d\r\n", wav_len);
		ke_led_flash_red();
		ke_audio_beep(KE_BEEP_ERR);
		return false;
	}

	if (!ke_net_wifi_online() && !ke_net_wifi_connect(15000)) {
		KE_LOG("没网，录音发不出去\r\n");
		ke_led_flash_red();
		ke_voice_say(KE_VOICE_NO_NET, abort_on_any_key);
		return false;
	}

	if (ke_api_upload(s_rec_wav, wav_len, NULL) == 0) {
		ke_voice_say(KE_VOICE_SENT, abort_on_any_key);
	} else {
		ke_led_flash_red();
		ke_voice_say(KE_VOICE_SEND_FAIL, abort_on_any_key);
	}
	return false;
}

/* ---------------------------------------------------------------- 下载 */

/* 把某条留言下载到 s_dl_buf；返回 0 成功 */
static int fetch_message(int id)
{
	if (s_dl_id == id && s_dl_len > 0) {
		return 0;
	}
	s_dl_id = 0;
	s_dl_len = 0;

	int n = ke_api_download(id, s_dl_buf, KE_MAX_MSG_BYTES, abort_on_key1);
	if (n == KE_HTTP_ABORTED) {
		KE_LOG("下载被按键打断\r\n");
		return KE_HTTP_ABORTED;
	}
	if (n == KE_API_NOT_FOUND) {
		KE_LOG("#%d 在服务端已被删除，从待播队列移除\r\n", id);
		return KE_API_NOT_FOUND;
	}
	if (n <= 0) {
		return -1;
	}
	s_dl_id = id;
	s_dl_len = n;
	KE_LOG("已下载 #%d：%d 字节\r\n", id, n);
	return 0;
}

/* ---------------------------------------------------------------- 播放 */

/* 选下一条要播的：队列里最老的没听过的；队列空就重听最近一条 */
static int pick_next_id(void)
{
	if (s_queue_n > 0) {
		return s_queue[0].id;
	}
	return s_last_played_id;
}

/* 播一条并处理回执；返回 true 表示可以继续播下一条（KEY2 切歌） */
static bool play_one(int id)
{
	s_play_cut_by_key2 = false;

	int fr = fetch_message(id);
	if (fr == KE_API_NOT_FOUND) {
		queue_remove(id);
		s_dl_id = 0;
		s_dl_len = 0;
		return s_queue_n > 0;      /* 还有别的就接着播 */
	}
	if (fr != 0) {
		ke_audio_beep(KE_BEEP_ERR);
		return false;
	}

	ke_led_set_state(KE_LED_PLAY);
	s_play_ignore_key2 = ke_key_raw_down(KE_KEY_2);
	int rc = ke_audio_play_wav(s_dl_buf, s_dl_len, abort_on_any_key);

	s_play_ignore_key2 = false;
	if (rc == 1 && ke_key_raw_down(KE_KEY_1)) {
		/* 孩子要说话：这条不算听过，留着下次再播 */
		KE_LOG("#%d 被 KEY1 打断，保留待播\r\n", id);
		return false;
	}

	if (rc == 0 || s_play_cut_by_key2) {
		/* 播完或主动切歌都算听过 */
		ke_api_ack(id);
		queue_remove(id);
		s_last_played_id = id;
		s_dl_id = 0;
		s_dl_len = 0;
	}

	if (rc == 1 && s_play_cut_by_key2) {
		return s_queue_n > 0;    /* 还有下一条就接着播 */
	}
	return false;
}

/* KEY2 长按：无条件重播服务端最新一条（不管之前听过没有） */
static void on_key2_long_pressed(void)
{
	int id = s_newest_id > 0 ? s_newest_id : s_last_played_id;
	KE_LOG("KEY2 长按：重播最新一条 #%d\r\n", id);
	if (id <= 0) {
		ke_audio_beep(KE_BEEP_NONE);
		ke_led_flash_green();
		return;
	}
	if (!ke_net_wifi_online() && !ke_net_wifi_connect(15000)) {
		ke_audio_beep(KE_BEEP_ERR);
		return;
	}
	s_dl_id = 0;                    /* 可能在队列里已被清掉，强制重新下载 */
	s_dl_len = 0;
	(void)play_one(id);             /* 只播这一条，不顺着队列往下播 */
}

static void on_key2_pressed(void)
{
	int id = pick_next_id();
	if (id <= 0) {
		KE_LOG("没有可播的留言\r\n");
		ke_audio_beep(KE_BEEP_NONE);
		ke_led_flash_green();
		return;
	}
	KE_LOG("KEY2：播放 #%d（队列 %d 条）\r\n", id, s_queue_n);

	if (!ke_net_wifi_online() && !ke_net_wifi_connect(15000)) {
		ke_audio_beep(KE_BEEP_ERR);
		return;
	}

	while (id > 0 && play_one(id)) {
		id = pick_next_id();
	}
}

/* ---------------------------------------------------------------- 收件箱 */

/* 长轮询一次；返回 0 正常，<0 出错，KE_HTTP_ABORTED 被按键打断 */
static int poll_inbox(void)
{
	ke_msg_t fresh[KE_MAX_QUEUE];
	int rc = ke_api_inbox(s_cursor, KE_WAIT_SECONDS, fresh, KE_MAX_QUEUE, &s_cursor,
	                      abort_on_any_key);
	if (rc == KE_HTTP_ABORTED) {
		return rc;
	}
	if (rc < 0) {
		return rc;
	}

	int added = 0;
	for (int i = 0; i < rc; i++) {
		/* 本地已经播过的不再入队（服务端也标了 played，这里只是保险） */
		if (fresh[i].id == s_last_played_id) {
			continue;
		}
		if (fresh[i].id > s_newest_id) {
			s_newest_id = fresh[i].id;
		}
		if (queue_add(fresh[i].id, fresh[i].duration_ms, fresh[i].size)) {
			added++;
		}
		s_cursor = fresh[i].id > s_cursor ? fresh[i].id : s_cursor;
	}
	if (added > 0) {
		KE_LOG("收到 %d 条新留言（队列 %d）\r\n", added, s_queue_n);
		ke_voice_say(KE_VOICE_NEW_MSG, abort_on_any_key);
	} else {
		static int quiet = 0;
		if (++quiet % 3 == 0) {      /* 约每分钟一行，证明它还活着 */
			KE_LOG("长轮询正常：无新留言（队列 %d）\r\n", s_queue_n);
		}
	}
	return rc;
}

/* ---------------------------------------------------------------- 主循环 */

/* 消抖边沿，或"阻塞期间按下过（现在已松开）"都算一次有效按键 */
static bool key_fired(ke_key_id_t id)
{
	if (ke_keys_take_press(id)) {
		s_tap_pending[id] = false;
		return true;
	}
	/* 阻塞期间按下、现在还按着：不要清锁存，等松开或消抖边沿 */
	if (s_tap_pending[id] && !ke_key_raw_down(id)) {
		s_tap_pending[id] = false;
		KE_LOG("KEY%d：阻塞期间被按下又松开，补触发一次\r\n", id == KE_KEY_1 ? 1 : 2);
		return true;
	}
	return false;
}

static int s_prefetch_fail;

static void refresh_idle_led(void)
{
	if (s_queue_n > 0) {
		ke_led_set_state(KE_LED_NEW);
	} else {
		ke_led_set_state(KE_LED_OFF);
	}
}

static void app_task(void *arg)
{
	/* PSRAM 是唯一放得下这些缓冲的地方（内部 SRAM 只有 640 KB）。
	 * 分配失败就别往下走——之前没检查，KEY1 一按就往 NULL 写，直接把 AP 打崩，
	 * 表现为"CP 心跳超时 + Assert at mb_ipc_task"，很难查。 */
	for (int attempt = 1; attempt <= 5; attempt++) {
		s_rec_pcm = psram_malloc(KE_REC_MAX_SAMPLES * sizeof(int16_t));
		s_rec_wav = psram_malloc(KE_WAV_MAX_BYTES);
		s_dl_buf = psram_malloc(KE_MAX_MSG_BYTES);
		if (s_rec_pcm && s_rec_wav && s_dl_buf) {
			break;
		}
		KE_LOG("PSRAM 分配失败（第 %d 次）：rec=%p wav=%p dl=%p\r\n",
		       attempt, s_rec_pcm, s_rec_wav, s_dl_buf);
		if (s_rec_pcm) { psram_free(s_rec_pcm); s_rec_pcm = NULL; }
		if (s_rec_wav) { psram_free(s_rec_wav); s_rec_wav = NULL; }
		if (s_dl_buf) { psram_free(s_dl_buf); s_dl_buf = NULL; }
		rtos_delay_milliseconds(2000);
	}
	KE_LOG("PSRAM: rec=%p wav=%p dl=%p （%d + %d + %d KB）\r\n",
	       s_rec_pcm, s_rec_wav, s_dl_buf,
	       (int)(KE_REC_MAX_SAMPLES * 2 / 1024), KE_WAV_MAX_BYTES / 1024,
	       KE_MAX_MSG_BYTES / 1024);
	if (!s_rec_pcm || !s_rec_wav || !s_dl_buf) {
		/* 红灯常亮的双闪表示"起不来"，同时每 5 秒重复打印原因 */
		while (1) {
			ke_led_set_state(KE_LED_ERROR);
			KE_LOG("PSRAM 分配失败，无法录音/播放。检查 partitions/bk7258/ram_regions.csv "
			       "里的 AP_PSRAM_HEAP 是否够 4 MB 以上\r\n");
			rtos_delay_milliseconds(5000);
		}
	}

	ke_voice_init();

	if (ke_config()->ssid[0]) {
		ke_voice_say(KE_VOICE_NET_CONNECTING, abort_on_any_key);
	}
	ke_led_set_state(KE_LED_WIFI);
	bool net = ke_net_wifi_connect(20000);
	if (ke_config()->ssid[0]) {
		ke_voice_say(net ? KE_VOICE_NET_OK : KE_VOICE_NET_FAIL, abort_on_any_key);
	}
	refresh_idle_led();

	int net_fail = 0;
	for (int i = 0; i < 3; i++) {
		ke_keys_log_raw("boot");
		rtos_delay_milliseconds(500);
	}
	s_newest_id = ke_api_latest_id();
	KE_LOG("就绪：按住 KEY1 说话，拍 KEY2 听，长按 KEY2 重播最新一条（最新 #%d）\r\n",
	       s_newest_id);
	if (ke_config_claimed()) {
		/* 只在开机时讲一次怎么用：平时靠灯的呼吸/闪烁和一声"滴"就够了 */
		ke_voice_say(KE_VOICE_READY, abort_on_any_key);
	}

	uint32_t boot_ms = rtos_get_time();
	int raw_div = 0;

	while (1) {
		ke_keys_poll();

		/* 双键同时按住 ≥ 5 秒 → 蓝牙配置模式。
		 * 放在最前面（包括“还没配对”之前）：如果设备本来就没配好，
		 * 那这个手势就是用户唯一的入口。录音中那个路径在 ke_audio_record
		 * 里检测（因为按键会把主循环卡在录音里）。 */
		if (ke_key_raw_down(KE_KEY_1) && ke_key_raw_down(KE_KEY_2)) {
			if (s_both_since == 0) {
				s_both_since = rtos_get_time();
			} else if (rtos_get_time() - s_both_since >= KE_SETUP_HOLD_MS) {
				s_both_since = 0;
				s_tap_pending[KE_KEY_1] = false;
				s_tap_pending[KE_KEY_2] = false;
				enter_setup();
				continue;
			}
		} else {
			s_both_since = 0;
		}

		/* 串口 `kinecho claim <配对码>` 排过来的请求：优先处理，
		 * 因为它已经把正在挂着的长轮询打断了（abort_on_* 里判断）。 */
		const char *claim_code = ke_cli_take_claim_code();
		if (claim_code) {
			do_claim(claim_code);
			continue;
		}

		/* 没配对就只能等配：录了也传不出去，不如用灯和日志把原因说清楚。 */
		if (!ke_config_claimed()) {
			static bool told;
			ke_led_set_state(KE_LED_SETUP);
			if (!told) {
				told = true;
				KE_LOG("还没配对：同时按住两个键 5 秒进蓝牙配置，"
				       "或串口输 `kinecho claim <配对码>`\r\n");
				ke_config_log();
				ke_voice_say(KE_VOICE_UNPAIRED, abort_on_any_key);
			}
			rtos_delay_milliseconds(200);
			continue;
		}

		/* 开机 20 秒内每 2 秒打一次引脚原始电平，方便核对接线/极性 */
		if (rtos_get_time() - boot_ms < 20000 && ++raw_div % 100 == 0) {
			ke_keys_log_raw("alive");
		}

		if (!ke_key_raw_down(KE_KEY_1)) {
			s_key1_armed = true;      /* 见过松开，之后按下才算数 */
		}
		if (!ke_key_raw_down(KE_KEY_2)) {
			s_key2_armed = true;
		}

			if (key_fired(KE_KEY_1)) {
				if (!s_key1_armed) {
					KE_LOG("KEY1 一直读到低电平，先忽略（检查接线/极性）；"
					       "看到一次松开后就正常了\r\n");
					refresh_idle_led();
					continue;
				}
				if (on_key1_pressed()) {
					enter_setup();
				}
				refresh_idle_led();
				continue;
			}
		if (!s_k2_waiting && key_fired(KE_KEY_2)) {
			if (!s_key2_armed) {
				KE_LOG("KEY2 上电时读到低电平，先忽略（等一次松开）\r\n");
				refresh_idle_led();
				continue;
			}
			s_k2_waiting = true;
			s_k2_press_ms = rtos_get_time();
			continue;
		}
		if (s_k2_waiting) {
			/* 不在这里做网络操作：短按/长按判定最多 800 ms，等完再干活 */
			if (ke_key_raw_down(KE_KEY_2)) {
				if (rtos_get_time() - s_k2_press_ms >= KE_KEY2_LONG_MS) {
					if (ke_key_raw_down(KE_KEY_1)) {
						/* 双键都按着：用户要配网，不要在这里触发“重播最新”
						 * （那会走网络，把上面的配网计时卡死） */
						rtos_delay_milliseconds(20);
						continue;
					}
					s_k2_waiting = false;
					on_key2_long_pressed();
					refresh_idle_led();
					continue;
				}
			} else {
				s_k2_waiting = false;
				on_key2_pressed();
				refresh_idle_led();
				continue;
			}
			rtos_delay_milliseconds(10);
			continue;
		}

		if (!ke_net_wifi_online()) {
			ke_led_set_state(KE_LED_WIFI);
			ke_net_wifi_connect(20000);
			refresh_idle_led();
		}

		/* 空闲时预取队列头，拍 KEY2 就能立刻出声。
		 * 注意：失败必须能自愈——曾经因为服务端已删除的消息一直 404，
		 * 这里每 1 秒重试一次，既不出声也永远轮询不到新消息（表现为"按键没反应"）。 */
		if (s_queue_n > 0 && s_dl_id != s_queue[0].id) {
			int head = s_queue[0].id;
			int fr = fetch_message(head);
			if (fr == 0) {
				s_prefetch_fail = 0;
			} else if (fr == KE_API_NOT_FOUND || ++s_prefetch_fail >= 5) {
				KE_LOG("放弃 #%d（%s），从队列移除\r\n", head,
				       fr == KE_API_NOT_FOUND ? "服务端已删除" : "连续下载失败");
				queue_remove(head);
				s_prefetch_fail = 0;
			} else {
				rtos_delay_milliseconds(1000);
			}
			refresh_idle_led();
			continue;
		}

		refresh_idle_led();

		int rc = poll_inbox();
		if (rc == KE_HTTP_ABORTED) {
			continue;               /* 按键打断了长轮询，回到循环顶部处理 */
		}
		if (rc < 0) {
			net_fail++;
			KE_LOG("长轮询失败 %d 次\r\n", net_fail);
			if (net_fail >= 2) {
				ke_led_flash_red();     /* 连续失败才闪一下，别和绿呼吸交替闪 */
			}
			rtos_delay_milliseconds(1500);
			if (!ke_net_wifi_online()) {
				ke_net_wifi_restart();
				ke_net_wifi_connect(20000);
			}
			continue;
		}
		net_fail = 0;
	}
}

/* ---------------------------------------------------------------- 入口 */

int main(void)
{
	BK_LOGI(TAG, "KinEcho 启动\r\n");
	bk_init();

	/* 配置必须在用网之前读：easyflash 在 bk_init() 里已经初始化好了 */
	ke_config_init();
	ke_log_init();
	ke_cli_init();

	ke_led_init();
	ke_keys_init();
	ke_audio_init();

	/* 亮度/音量是 App 通过蓝牙配置的持久参数，开机就按配置生效 */
	ke_led_set_brightness(ke_config_led());
	ke_audio_set_volume(ke_config_volume());

	beken_thread_t th = NULL;
	rtos_create_thread(&th, BEKEN_DEFAULT_WORKER_PRIORITY, "ke_led",
	                   (beken_thread_function_t)ke_led_task, 2048, NULL);
	rtos_create_thread(&th, BEKEN_DEFAULT_WORKER_PRIORITY, "ke_app",
	                   /* 8192：配网路径会在本任务里走完 connect + claim
	                    * （ke_net 的请求/响应头都在栈上），比纯业务路径多约 2 KB */
	                   (beken_thread_function_t)app_task, 8192, NULL);
	return 0;
}
