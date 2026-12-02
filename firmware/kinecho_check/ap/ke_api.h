// SPDX-License-Identifier: Apache-2.0
/*
 * KinEcho 协议封装（服务端接口见 docs/protocol.md）
 *
 * 设备只走**设备面**接口，认证用 claim 拿到的 per-device token：
 *
 *   POST /api/v1/devices/claim                       配对码 → 设备令牌
 *   POST /api/v1/device/<id>/messages                body = WAV（上传录音）
 *   GET  /api/v1/device/<id>/inbox?wait=&after=&limit= 长轮询待播留言
 *   GET  /api/v1/device/<id>/messages/<n>/audio      下载某条 WAV
 *   POST /api/v1/device/<id>/messages/<n>/played     回报"播过了"
 *   GET  /api/v1/device/<id>/latest                  最新一条下行留言的 id
 */
#pragma once

#include <stdint.h>
#include <stdbool.h>

/* 服务端已经没有这条留言了（父母在网页上删掉） */
#define KE_API_NOT_FOUND   (-404)

typedef struct {
	int id;
	int duration_ms;
	int size;
} ke_msg_t;

/*
 * 用一次性配对码换设备令牌。
 * 成功返回 0，并把令牌写进 out_token（cap 至少 64）；失败返回 <0。
 * 调用成功后由调用方负责 ke_config_set_token() + ke_config_save()。
 */
int ke_api_claim(const char *code, char *out_token, int cap);

/* 上传一条录音；成功返回 0，并在 out_id 里给出服务端 id（可为 NULL） */
int ke_api_upload(const uint8_t *wav, int len, int *out_id);

/* 长轮询。最多取 max 条到 out，返回条数；<0 为错误（KE_HTTP_ABORTED 表示被按键打断） */
int ke_api_inbox(int after, int wait_s, ke_msg_t *out, int max, int *cursor,
                 int (*abort_cb)(void));

/* 下载某条留言的 WAV 到 buf。返回字节数；<0 为错误 */
int ke_api_download(int id, uint8_t *buf, int cap, int (*abort_cb)(void));

/* 回报已播放 */
int ke_api_ack(int id);

/* 查服务端这个设备最新一条**下行**留言的 id（不区分是否听过）；0 = 没有/失败 */
int ke_api_latest_id(void);
