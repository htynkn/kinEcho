// SPDX-License-Identifier: Apache-2.0
/*
 * KinEcho 协议封装（服务端接口见 docs/protocol.md）
 *
 *   POST /api/v1/messages?direction=up&device=<id>   body = WAV   （上传录音）
 *   GET  /api/v1/device/<id>/inbox?wait=&after=       长轮询待播留言
 *   GET  /api/v1/messages/<id>/audio                  下载某条 WAV
 *   POST /api/v1/messages/<id>/played                 回报"播过了"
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

/* 上传一条录音；成功返回 0，并在 out_id 里给出服务端 id（可为 NULL） */
int ke_api_upload(const uint8_t *wav, int len, int *out_id);

/* 长轮询。最多取 max 条到 out，返回条数；<0 为错误（KE_HTTP_ABORTED 表示被按键打断） */
int ke_api_inbox(int after, int wait_s, ke_msg_t *out, int max, int *cursor,
                 int (*abort_cb)(void));

/* 下载某条留言的 WAV 到 buf。返回字节数；<0 为错误 */
int ke_api_download(int id, uint8_t *buf, int cap, int (*abort_cb)(void));

/* 回报已播放 */
int ke_api_ack(int id);

/* 查服务端这个设备最新一条留言的 id（不区分是否听过）；0 = 没有/失败 */
int ke_api_latest_id(void);
