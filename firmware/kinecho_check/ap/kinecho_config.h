// SPDX-License-Identifier: Apache-2.0
/*
 * KinEcho 固件**构建配置**。这里只放"公开且和家庭隐私无关"的东西：
 * 引脚、音频参数、超时、日志。
 *
 * 服务端地址 / Wi-Fi / 设备令牌属于私密信息，**不能进 git**，分两条路给：
 *
 *   1) 运行期（推荐）：烧完板用串口配，存在 easyflash 里，不落代码也不落 git
 *         kinecho host kinecho.example.com 443
 *         kinecho wifi 你家Wi-Fi名 你家Wi-Fi口令
 *         kinecho claim ABCD-EFGH        # 家长网页上拿的一次性配对码
 *         kinecho show
 *
 *   2) 编译期（首次烧板图省事）：把 ap/ke_local.h.example 复制成 ap/ke_local.h
 *      再填值。ke_local.h 已在 .gitignore 里；没有这个文件也能正常编译，
 *      设备会进"待配对"状态（琥珀三闪）并等你用串口配。
 */
#pragma once

#include "ke_log.h"   /* KE_LOG 走 ke_log_printf，见文件末尾 */

/* ---------------------------------------------------------------- 本地私密配置 */
#if defined(__has_include)
#  if __has_include("ke_local.h")
#    include "ke_local.h"
#  endif
#endif

/* 没有 ke_local.h，或者 ke_local.h 里没写某一项时，用下面的空默认值。
 * 空值 = "还没配"，设备会提示怎么配，而不是拿一个假地址去连。 */
#ifndef KE_WIFI_SSID
#define KE_WIFI_SSID          ""
#endif
#ifndef KE_WIFI_PASSWORD
#define KE_WIFI_PASSWORD      ""
#endif
#ifndef KE_SERVER_HOST
#define KE_SERVER_HOST        ""
#endif
#ifndef KE_SERVER_PORT
#define KE_SERVER_PORT        80
#endif
#ifndef KE_SERVER_TLS
#define KE_SERVER_TLS         0     /* 1 = https（mbedtls，见 ke_tls.c）；纯局域网 http 就留 0 */
#endif
#ifndef KE_SERVER_FALLBACK_IP
#define KE_SERVER_FALLBACK_IP ""    /* 域名解析失败时的兜底 IP，可留空 */
#endif
#ifndef KE_TOKEN
#define KE_TOKEN              ""    /* 留空 = 还没配对 */
#endif
#ifndef KE_DEVICE_ID
#define KE_DEVICE_ID          "kinecho"
#endif

/* TLS 信任锚（可选）：填一坨 PEM 就是"只用这张根证书验证服务器"（自建 CA）。
 * 留空 = 用内置的 Let's Encrypt 根（ke_ca.c）。配网页上传的根证书优先级更高。 */
#ifndef KE_TLS_CA_PEM
#define KE_TLS_CA_PEM         ""
#endif

/* ---------------------------------------------------------------- 引脚 */
/* 见 firmware/README.md 第 3 节的实测引脚表 */
#define KE_PIN_KEY1           GPIO_3    /* 按住说话（左键） */
#define KE_PIN_KEY2           GPIO_4    /* 拍一下听（右键） */
#define KE_PIN_LED            GPIO_16   /* WS2812B 单灯，SPI0_MOSI 复用脚 */
#define KE_PIN_AMP_CTRL       GPIO_19   /* NS4168 SHUTDOWN，高电平开 */

/* ---------------------------------------------------------------- 音频 */
/* DMIC 采集用 32 kHz（驱动支持的最高性价比档），上传/回放统一 16 kHz：
 * 数据量减半，网页端 MediaRecorder 也按 16 kHz 编码，两边格式一致不用转码。 */
#define KE_MIC_RATE           32000
#define KE_AUDIO_RATE         16000
#define KE_MIC_DECIMATE       (KE_MIC_RATE / KE_AUDIO_RATE)

#define KE_REC_MAX_MS         20000     /* 单条录音上限（松手/到点都停） */
#define KE_REC_MIN_MS         400       /* 太短的按下当误触丢掉 */
#define KE_SETUP_HOLD_MS      5000      /* 两个键同时按住多久进配网模式 */
#define KE_MAX_MSG_BYTES      (2 * 1024 * 1024)   /* 与服务端上限一致 */
#define KE_MAX_QUEUE          8         /* 本地最多记住多少条待播留言 */

/* ---------------------------------------------------------------- 调试 */
/* 日志走 ke_log：串口 + 蓝牙双出口，等级可在 App 里调（见 ke_log.h）。
 * 全部走 INFO 级；以后要分级别再用 KE_LOGE / KE_LOGW。 */
#define KE_LOG(...)           ke_log_printf(KE_LOG_INFO, __VA_ARGS__)
