// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <os/str.h>
#include <stdarg.h>
#include <stdio.h>

#include <components/bluetooth/bk_ble.h>
#include <modules/wifi.h>

#include "kinecho_config.h"
#include "ke_config.h"
#include "ke_log.h"
#include "ke_ble.h"

#define TAG "KE-BLE"

#define KE_BLE_PRF_TASK_ID   30
#define KE_BLE_ACTV_IDX      0

#define KE_BLE_SVC_UUID      0xFE00
#define KE_BLE_REQ_UUID      0xFE01
#define KE_BLE_STATE_UUID    0xFE02
#define KE_BLE_INFO_UUID     0xFE03
#define KE_BLE_RESULT_UUID   0xFE04
#define KE_BLE_LOG_UUID      0xFE05

#define KE_BLE_CMD_TIMEOUT   3000
#define KE_BLE_MAX_MTU       247

/* ---------------------------------------------------------------- 数据库 */

enum {
	KE_BLE_IDX_SVC,

	KE_BLE_IDX_REQ_DECL,
	KE_BLE_IDX_REQ_VALUE,

	KE_BLE_IDX_STATE_DECL,
	KE_BLE_IDX_STATE_VALUE,
	KE_BLE_IDX_STATE_DESC,

	KE_BLE_IDX_INFO_DECL,
	KE_BLE_IDX_INFO_VALUE,

	KE_BLE_IDX_RESULT_DECL,
	KE_BLE_IDX_RESULT_VALUE,

	KE_BLE_IDX_LOG_DECL,
	KE_BLE_IDX_LOG_VALUE,
	KE_BLE_IDX_LOG_DESC,

	KE_BLE_IDX_NB,
};

#define DECL_PRIMARY_SERVICE_16   {0x00, 0x28, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0}
#define DECL_CHARACTERISTIC_16    {0x03, 0x28, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0}
#define DESC_CLIENT_CHAR_CFG_16   {0x02, 0x29, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0}

static ble_attm_desc_t s_db[KE_BLE_IDX_NB] = {
	[KE_BLE_IDX_SVC] = {{KE_BLE_SVC_UUID & 0xFF, KE_BLE_SVC_UUID >> 8},
	                    BK_BLE_PERM_SET(RD, ENABLE), 0, 0},

	[KE_BLE_IDX_REQ_DECL]  = {DECL_CHARACTERISTIC_16, BK_BLE_PERM_SET(RD, ENABLE), 0, 0},
	[KE_BLE_IDX_REQ_VALUE] = {{KE_BLE_REQ_UUID & 0xFF, KE_BLE_REQ_UUID >> 8},
	                          BK_BLE_PERM_SET(WRITE_REQ, ENABLE) | BK_BLE_PERM_SET(WRITE_COMMAND, ENABLE),
	                          BK_BLE_PERM_SET(RI, ENABLE) | BK_BLE_PERM_SET(UUID_LEN, UUID_16), 128},

	[KE_BLE_IDX_STATE_DECL]  = {DECL_CHARACTERISTIC_16, BK_BLE_PERM_SET(RD, ENABLE), 0, 0},
	[KE_BLE_IDX_STATE_VALUE] = {{KE_BLE_STATE_UUID & 0xFF, KE_BLE_STATE_UUID >> 8},
	                            BK_BLE_PERM_SET(RD, ENABLE) | BK_BLE_PERM_SET(NTF, ENABLE),
	                            BK_BLE_PERM_SET(RI, ENABLE) | BK_BLE_PERM_SET(UUID_LEN, UUID_16), 16},
	[KE_BLE_IDX_STATE_DESC]  = {DESC_CLIENT_CHAR_CFG_16,
	                            BK_BLE_PERM_SET(RD, ENABLE) | BK_BLE_PERM_SET(WRITE_REQ, ENABLE), 0, 0},

	[KE_BLE_IDX_INFO_DECL]  = {DECL_CHARACTERISTIC_16, BK_BLE_PERM_SET(RD, ENABLE), 0, 0},
	[KE_BLE_IDX_INFO_VALUE] = {{KE_BLE_INFO_UUID & 0xFF, KE_BLE_INFO_UUID >> 8},
	                           BK_BLE_PERM_SET(RD, ENABLE),
	                           BK_BLE_PERM_SET(RI, ENABLE) | BK_BLE_PERM_SET(UUID_LEN, UUID_16), 196},

	[KE_BLE_IDX_RESULT_DECL]  = {DECL_CHARACTERISTIC_16, BK_BLE_PERM_SET(RD, ENABLE), 0, 0},
	[KE_BLE_IDX_RESULT_VALUE] = {{KE_BLE_RESULT_UUID & 0xFF, KE_BLE_RESULT_UUID >> 8},
	                             BK_BLE_PERM_SET(RD, ENABLE),
	                             BK_BLE_PERM_SET(RI, ENABLE) | BK_BLE_PERM_SET(UUID_LEN, UUID_16), 128},

	[KE_BLE_IDX_LOG_DECL]  = {DECL_CHARACTERISTIC_16, BK_BLE_PERM_SET(RD, ENABLE), 0, 0},
	[KE_BLE_IDX_LOG_VALUE] = {{KE_BLE_LOG_UUID & 0xFF, KE_BLE_LOG_UUID >> 8},
	                          BK_BLE_PERM_SET(NTF, ENABLE),
	                          BK_BLE_PERM_SET(RI, ENABLE) | BK_BLE_PERM_SET(UUID_LEN, UUID_16), 240},
	[KE_BLE_IDX_LOG_DESC]  = {DESC_CLIENT_CHAR_CFG_16,
	                          BK_BLE_PERM_SET(RD, ENABLE) | BK_BLE_PERM_SET(WRITE_REQ, ENABLE), 0, 0},
};

/* 广播数据在 start 里现拼：flags + 名字 KinEcho-XXX + 服务 UUID。
 * 名字里的 XXX 由 MAC 低 12 位算出来，同一台设备每次开机都一样。 */
static uint8_t s_adv[31];
static char s_name[16] = "KinEcho";

/* 一台设备一个稳定短码：取 WiFi STA MAC 最后三个字节的低 nibble，
 * 正好 3 位十六进制（4096 种）。MAC 是 efuse 里的出厂值，重烧固件也不变。 */
static void build_name(void)
{
	uint8_t mac[6] = {0};
	unsigned v = 0;

	if (bk_wifi_sta_get_mac(mac) == BK_OK) {
		v = ((unsigned)(mac[3] & 0x0F) << 8)
		    | ((unsigned)(mac[4] & 0x0F) << 4)
		    | (unsigned)(mac[5] & 0x0F);
	}
	os_snprintf(s_name, sizeof(s_name), "KinEcho-%03X", v);
}

static int build_adv(void)
{
	int n = 0;
	int nl = os_strlen(s_name);

	s_adv[n++] = 0x02;
	s_adv[n++] = 0x01;
	s_adv[n++] = 0x06;
	s_adv[n++] = (uint8_t)(nl + 1);
	s_adv[n++] = 0x09;                    /* complete local name */
	os_memcpy(s_adv + n, s_name, nl);
	n += nl;
	s_adv[n++] = 0x03;
	s_adv[n++] = 0x03;                    /* complete 16-bit service UUIDs */
	s_adv[n++] = KE_BLE_SVC_UUID & 0xFF;
	s_adv[n++] = KE_BLE_SVC_UUID >> 8;
	return n;
}

/* ---------------------------------------------------------------- 状态 */

static bool s_started;
static bool s_db_ready;
static bool s_adv_ready;
static beken_semaphore_t s_sema;
static beken_thread_t s_log_thread;
static volatile bool s_log_run;
static volatile uint8_t s_conn = 0xFF;
static volatile uint8_t s_state[2] = {KE_BLE_ST_IDLE, 0};
static volatile bool s_state_dirty;
static uint16_t s_mtu = 23;

static char s_result[128];
static char s_info[192];

/* 手机写进来的命令：一次只留一条，第二条在第一条处理完之前直接丢 */
static ke_ble_req_t s_req;
static volatile bool s_req_ready;

/* ---------------------------------------------------------------- 命令回调 */

static void cmd_cb(ble_cmd_t cmd, ble_cmd_param_t *param)
{
	(void)param;
	switch (cmd) {
	case BLE_CREATE_ADV:
	case BLE_SET_ADV_DATA:
	case BLE_START_ADV:
	case BLE_STOP_ADV:
	case BLE_DELETE_ADV:
		if (s_sema) {
			rtos_set_semaphore(&s_sema);
		}
		break;
	default:
		break;
	}
}

static bool wait_cmd(void)
{
	if (!s_sema) {
		return false;
	}
	return rtos_get_semaphore(&s_sema, KE_BLE_CMD_TIMEOUT) == BK_OK;
}

/* ---------------------------------------------------------------- INFO */

static void build_info(void)
{
	const ke_cfg_t *c = ke_config();
	os_snprintf(s_info, sizeof(s_info),
	            "{\"name\":\"%s\",\"dev\":\"%s\",\"ssid\":\"%s\",\"url\":\"%s://%s:%u\","
	            "\"paired\":%d,\"vol\":%d,\"led\":%d,\"log\":%d,\"mtu\":%u}",
	            s_name, c->device, c->ssid, c->tls ? "https" : "http",
	            c->host, (unsigned)c->port, ke_config_claimed() ? 1 : 0,
	            ke_config_volume(), ke_config_led(), ke_log_level(),
	            (unsigned)s_mtu);
}

/* ---------------------------------------------------------------- 通知 */

static void notify(uint16_t att_idx, const uint8_t *data, uint16_t len)
{
	if (s_conn == 0xFF || len == 0) {
		return;
	}
	/* 通知的 payload 上限是 MTU-3，超了宁可截断也不出错 */
	uint16_t max = s_mtu > 3 ? (uint16_t)(s_mtu - 3) : 20;
	if (len > max) {
		len = max;
	}
	bk_ble_send_noti_value(s_conn, len, (uint8_t *)data, KE_BLE_PRF_TASK_ID, att_idx);
}

void ke_ble_state(int state, int code)
{
	s_state[0] = (uint8_t)state;
	s_state[1] = (uint8_t)code;
	notify(KE_BLE_IDX_STATE_VALUE, (const uint8_t *)s_state, sizeof(s_state));
}

void ke_ble_set_result(const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	os_memset(s_result, 0, sizeof(s_result));
	vsnprintf(s_result, sizeof(s_result), fmt, ap);
	va_end(ap);
}

bool ke_ble_connected(void)
{
	return s_conn != 0xFF;
}

int ke_ble_mtu(void)
{
	return s_mtu;
}

/* ---------------------------------------------------------------- 协议栈事件 */

static void notice_cb(ble_notice_t notice, void *param)
{
	switch (notice) {
	case BLE_5_CREATE_DB: {
		ble_create_db_t *cd = (ble_create_db_t *)param;
		if (s_sema) {
			rtos_set_semaphore(&s_sema);
		}
		KE_LOG("蓝牙：GATT 库%s（status=%d）\r\n",
		       cd && cd->status == 0 ? "注册成功" : "注册失败", cd ? cd->status : -1);
		break;
	}
	case BLE_5_CONNECT_EVENT: {
		ble_conn_ind_t *ci = (ble_conn_ind_t *)param;
		s_conn = ci->conn_idx;
		KE_LOG("蓝牙：手机已连接（conn=%d）\r\n", ci->conn_idx);
		ke_ble_state(KE_BLE_ST_IDLE, KE_BLE_ERR_NONE);
		break;
	}
	case BLE_5_DISCONNECT_EVENT: {
		ble_discon_ind_t *di = (ble_discon_ind_t *)param;
		KE_LOG("蓝牙：手机断开（conn=%d reason=%d）\r\n", di->conn_idx, di->reason);
		s_conn = 0xFF;
		break;
	}
	case BLE_5_MTU_CHANGE: {
		ble_mtu_change_t *mt = (ble_mtu_change_t *)param;
		s_mtu = mt->mtu_size;
		KE_LOG("蓝牙：MTU=%u\r\n", (unsigned)s_mtu);
		break;
	}
	case BLE_5_ATT_INFO_REQ: {
		ble_att_info_req_t *ai = (ble_att_info_req_t *)param;
		ai->length = KE_BLE_MAX_MTU;
		ai->status = BK_ERR_BLE_SUCCESS;
		break;
	}
	case BLE_5_WRITE_EVENT: {
		ble_write_req_t *w = (ble_write_req_t *)param;
		if (w->att_idx == KE_BLE_IDX_REQ_VALUE) {
			if (s_req_ready || w->len < 1) {
				break;              /* 上一条还没处理完，丢掉这条 */
			}
			const uint8_t *p = w->value;
			uint16_t n = w->len;
			os_memset(&s_req, 0, sizeof(s_req));
			s_req.op = p[0];

			switch (s_req.op) {
			case KE_BLE_OP_SET_WIFI: {
				if (n < 3) {
					break;
				}
				uint8_t sl = p[1];
				if ((int)sl + 3 > n || sl >= sizeof(s_req.ssid)) {
					break;
				}
				os_memcpy(s_req.ssid, p + 2, sl);
				uint8_t pl = p[2 + sl];
				int off = 3 + sl;
				if ((int)pl + off > n || pl >= sizeof(s_req.pass)) {
					break;
				}
				os_memcpy(s_req.pass, p + off, pl);
				s_req_ready = true;
				break;
			}
			case KE_BLE_OP_SET_SERVER: {
				int len = n - 1;
				if (len <= 0 || len >= (int)sizeof(s_req.url)) {
					break;
				}
				os_memcpy(s_req.url, p + 1, len);
				s_req_ready = true;
				break;
			}
			case KE_BLE_OP_SET_CODE: {
				int len = n - 1;
				if (len <= 0 || len >= (int)sizeof(s_req.code)) {
					break;
				}
				os_memcpy(s_req.code, p + 1, len);
				s_req_ready = true;
				break;
			}
			case KE_BLE_OP_SET_VOLUME:
			case KE_BLE_OP_SET_LED:
			case KE_BLE_OP_SET_LOG: {
				if (n < 2) {
					break;
				}
				s_req.value = p[1];
				s_req_ready = true;
				break;
			}
			case KE_BLE_OP_APPLY:
			case KE_BLE_OP_GET:
			case KE_BLE_OP_REBOOT:
			case KE_BLE_OP_CLEAR:
				s_req_ready = true;
				break;
			default:
				KE_LOG("蓝牙：未知命令 0x%02x\r\n", s_req.op);
				break;
			}
		} else if (w->att_idx == KE_BLE_IDX_STATE_DESC
		           || w->att_idx == KE_BLE_IDX_LOG_DESC) {
			/* CCCD：连上以后手机要主动打开通知，这里只打印，发送时协议栈会自己过滤 */
			bool on = w->len >= 2 && w->value[0] != 0;
			KE_LOG("蓝牙：%s 通知 %s\r\n",
			       w->att_idx == KE_BLE_IDX_LOG_DESC ? "日志" : "状态", on ? "开" : "关");
		}
		break;
	}
	case BLE_5_READ_EVENT: {
		ble_read_req_t *r = (ble_read_req_t *)param;
		switch (r->att_idx) {
		case KE_BLE_IDX_STATE_VALUE:
			bk_ble_read_response_value(r->conn_idx, sizeof(s_state),
			                           (uint8_t *)s_state, r->prf_id, r->att_idx);
			break;
		case KE_BLE_IDX_INFO_VALUE:
			build_info();
			bk_ble_read_response_value(r->conn_idx, os_strlen(s_info),
			                           (uint8_t *)s_info, r->prf_id, r->att_idx);
			break;
		case KE_BLE_IDX_RESULT_VALUE:
			bk_ble_read_response_value(r->conn_idx, os_strlen(s_result),
			                           (uint8_t *)s_result, r->prf_id, r->att_idx);
			break;
		default:
			break;
		}
		break;
	}
	default:
		break;
	}
}

/* ---------------------------------------------------------------- 命令队列 */

bool ke_ble_take_req(ke_ble_req_t *out)
{
	if (!s_req_ready) {
		return false;
	}
	*out = s_req;
	os_memset(&s_req, 0, sizeof(s_req));
	s_req_ready = false;
	return true;
}

/* ---------------------------------------------------------------- 日志泵 */

static void log_task(void *arg)
{
	(void)arg;
	char buf[200];

	while (1) {
		if (!s_log_run) {
			rtos_delay_milliseconds(200);
			continue;
		}
		int n = ke_log_take(buf + 1, sizeof(buf) - 1);
		if (n <= 0) {
			rtos_delay_milliseconds(100);
			continue;
		}
		buf[0] = 0x01;                 /* 0x01 = 日志文本分片 */
		notify(KE_BLE_IDX_LOG_VALUE, (const uint8_t *)buf, (uint16_t)(n + 1));
		rtos_delay_milliseconds(30);   /* 别把连接事件挤满 */
	}
}

void ke_ble_log_push(const char *data, int len)
{
	uint8_t frame[200];
	if (len <= 0 || len > (int)sizeof(frame) - 1) {
		return;
	}
	frame[0] = 0x01;
	os_memcpy(frame + 1, data, len);
	notify(KE_BLE_IDX_LOG_VALUE, frame, (uint16_t)(len + 1));
}

/* ---------------------------------------------------------------- 启停 */

static bool create_db(void)
{
	struct bk_ble_db_cfg cfg;
	os_memset(&cfg, 0, sizeof(cfg));
	cfg.att_db = s_db;
	cfg.att_db_nb = KE_BLE_IDX_NB;
	cfg.prf_task_id = KE_BLE_PRF_TASK_ID;
	cfg.start_hdl = 0;
	cfg.svc_perm = BK_BLE_PERM_SET(SVC_UUID_LEN, UUID_16);
	cfg.uuid[0] = KE_BLE_SVC_UUID & 0xFF;
	cfg.uuid[1] = KE_BLE_SVC_UUID >> 8;

	if (bk_ble_create_db(&cfg) != BK_ERR_BLE_SUCCESS) {
		return false;
	}
	return wait_cmd();
}

static bool start_adv(void)
{
	ble_adv_param_t adv;
	os_memset(&adv, 0, sizeof(adv));
	adv.chnl_map = 7;
	adv.adv_intv_min = 160;      /* 100 ms：够快能被扫到，又不至于太费电 */
	adv.adv_intv_max = 240;
	adv.own_addr_type = OWN_ADDR_TYPE_PUBLIC_ADDR;
	adv.adv_type = 0;
	adv.adv_prop = 3;            /* 可连接 + 可扫描 */
	adv.prim_phy = 1;
	adv.second_phy = 1;

	if (!s_adv_ready) {
		if (bk_ble_create_advertising(KE_BLE_ACTV_IDX, &adv, cmd_cb) != BK_ERR_BLE_SUCCESS) {
			return false;
		}
		if (!wait_cmd()) {
			return false;
		}
		s_adv_ready = true;
	}
	int adv_len = build_adv();
	if (bk_ble_set_adv_data(KE_BLE_ACTV_IDX, s_adv, (uint8_t)adv_len, cmd_cb) != BK_ERR_BLE_SUCCESS) {
		return false;
	}
	if (!wait_cmd()) {
		return false;
	}
	if (bk_ble_start_advertising(KE_BLE_ACTV_IDX, 0, cmd_cb) != BK_ERR_BLE_SUCCESS) {
		return false;
	}
	return wait_cmd();
}

bool ke_ble_config_start(void)
{
	if (s_started) {
		return true;
	}

	if (!s_sema && rtos_init_semaphore(&s_sema, 1) != BK_OK) {
		KE_LOG("蓝牙：信号量创建失败\r\n");
		return false;
	}

	build_name();
	bk_ble_set_notice_cb(notice_cb);
	bk_ble_set_max_mtu(KE_BLE_MAX_MTU);

	/* 协议栈是 bk_init 里 app_ble_init() 起的，这里可能还没完全就绪，重试几次 */
	for (int attempt = 1; !s_db_ready && attempt <= 3; attempt++) {
		if (create_db()) {
			s_db_ready = true;
			break;
		}
		KE_LOG("蓝牙：GATT 库还没建好（第 %d 次），稍后重试\r\n", attempt);
		rtos_delay_milliseconds(500);
	}
	if (!s_db_ready) {
		ke_ble_set_result("蓝牙协议栈没起来");
		return false;
	}

	if (!start_adv()) {
		KE_LOG("蓝牙：广播启动失败\r\n");
		ke_ble_set_result("蓝牙广播启动失败");
		return false;
	}

	s_state[0] = KE_BLE_ST_IDLE;
	s_state[1] = KE_BLE_ERR_NONE;
	build_info();
	ke_ble_set_result("等待 App 下发配置");

	if (!s_log_thread) {
		rtos_create_thread(&s_log_thread, BEKEN_DEFAULT_WORKER_PRIORITY, "ke_logp",
		                   (beken_thread_function_t)log_task, 3072, NULL);
	}
	s_log_run = true;
	s_started = true;
	KE_LOG("蓝牙配置已就绪：广播名 %s，服务 0x%04X\r\n", s_name, KE_BLE_SVC_UUID);
	return true;
}

void ke_ble_config_stop(void)
{
	if (!s_started) {
		return;
	}
	s_log_run = false;

	if (s_conn != 0xFF) {
		bk_ble_disconnect(s_conn);
		s_conn = 0xFF;
	}
	if (s_adv_ready) {
		bk_ble_stop_advertising(KE_BLE_ACTV_IDX, cmd_cb);
		wait_cmd();
	}
	s_started = false;
	KE_LOG("蓝牙配置已关闭\r\n");
}
