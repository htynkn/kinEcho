// SPDX-License-Identifier: Apache-2.0
// 自动生成，不要手改：firmware/tools/gen_voice.py

#pragma once

/* 语音提示 ID。加/删提示语改 gen_voice.py 的 PROMPTS 后重跑脚本。 */
typedef enum {
	KE_VOICE_NET_CONNECTING,
	KE_VOICE_NET_OK,
	KE_VOICE_NET_FAIL,
	KE_VOICE_SETUP,
	KE_VOICE_PAIRED,
	KE_VOICE_UNPAIRED,
	KE_VOICE_NEW_MSG,
	KE_VOICE_SAY,
	KE_VOICE_SENT,
	KE_VOICE_SEND_FAIL,
	KE_VOICE_NO_NET,
	KE_VOICE_READY,
	KE_VOICE_COUNT
} ke_voice_id_t;
