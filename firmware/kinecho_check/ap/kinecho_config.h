// SPDX-License-Identifier: Apache-2.0
/*
 * KinEcho 固件配置：所有需要"改一下适配自己家"的东西都在这一个文件里。
 *
 * 改完必须重新编译烧录（没有配网流程，Wi-Fi 和服务端地址都是编进固件的）。
 */
#pragma once

/* ---------------------------------------------------------------- 网络 */
/* 家里路由器 */
#define KE_WIFI_SSID          "315home"
#define KE_WIFI_PASSWORD      "sdxsdxsdxsdx"

/* 跑 server/ 那台机器的 IP。用 DHCP 的话记得在路由器上给它留固定 IP，
 * 否则换了地址设备就连不上（设备没有屏幕，不方便现场改）。 */
#define KE_SERVER_HOST        "192.168.31.48"
#define KE_SERVER_PORT        8000
/* 设备令牌：服务端已经改成"配对码 claim -> per-device token"（见 docs/protocol.md §3.0）。
 * 这里暂时还是编译期写死（固件侧迁移还没做）；正式做法是配网后写进 easyflash 配置区。
 * 服务端不再接受旧的全局共享口令。 */
#define KE_TOKEN              "<claim 得到的令牌>"
/* 设备名，服务端 KINECHO_DEVICE_ID 一致 */
#define KE_DEVICE_ID          "kinecho"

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
#define KE_MAX_MSG_BYTES      (2 * 1024 * 1024)   /* 与服务端上限一致 */
#define KE_MAX_QUEUE          8         /* 本地最多记住多少条待播留言 */

/* ---------------------------------------------------------------- 调试 */
#define KE_LOG(...)           BK_LOGI("KINE", __VA_ARGS__)
