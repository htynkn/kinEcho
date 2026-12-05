// SPDX-License-Identifier: Apache-2.0
/*
 * 设备配置：easyflash 里存一份，编译期默认值兜底。
 *
 * 为什么要有配置区
 * ------------------------------------------------------------------
 * 设备没有屏幕，所以服务端地址、配对令牌、Wi-Fi 口令都不能靠"改代码重新烧录"
 * 来改——那是最后手段，不是唯一手段。串口 CLI（现在）和配网页面（以后）写的是
 * 同一份结构体，掉电不丢。
 *
 * 防砖约定
 * ------------------------------------------------------------------
 *   1. 整块结构存成 easyflash 的一个 blob，带 magic + version + crc32；
 *   2. 读失败 / 校验不过 / 版本不认识 → 全部回落到 kinecho_config.h 的默认值；
 *   3. 任何情况下都允许启动，绝不因为"配置坏了"卡死在半路；
 *   4. 域名解析失败时可以用 fallback_ip 兜底（家里路由器的 DNS 有时会抽风）。
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#define KE_CFG_MAGIC      0x4B454346u   /* "KECF" */
#define KE_CFG_VERSION    2             /* v2：新增 volume / led 两个字节 */
#define KE_CFG_VERSION_V1 1

/* 默认音量/灯亮度（百分数）。0 = 静音/全灭，改完立即生效并落盘。 */
#define KE_CFG_DEF_VOLUME 70
#define KE_CFG_DEF_LED    80

#define KE_CFG_HOST_LEN   64
#define KE_CFG_IP_LEN     16
#define KE_CFG_DEV_LEN    32
#define KE_CFG_TOK_LEN    64
#define KE_CFG_SSID_LEN   33
#define KE_CFG_PASS_LEN   65

typedef struct {
	uint32_t magic;
	uint16_t version;
	uint16_t crc;

	char     host[KE_CFG_HOST_LEN];      /* 域名或 IP */
	char     fallback_ip[KE_CFG_IP_LEN]; /* DNS 挂了时的兜底 IP，可留空 */
	uint16_t port;
	uint8_t  tls;                        /* 0 = http；1 = https（ke_tls.c） */
	uint8_t  reserved;

	char     device[KE_CFG_DEV_LEN];     /* 设备名，claim 时上报 */
	char     token[KE_CFG_TOK_LEN];      /* 配对后拿到的 per-device token */
	char     ssid[KE_CFG_SSID_LEN];
	char     pass[KE_CFG_PASS_LEN];

	/* v2 新增，放在末尾：v1 的 blob 字节偏移完全不变，可以直接迁移 */
	uint8_t  volume;                     /* 0-100 播放音量 */
	uint8_t  led;                        /* 0-100 灯亮度 */
} ke_cfg_t;

/* 从 easyflash 读取；没有/坏了就用编译期默认值。必须在 bk_init() 之后调用。 */
void ke_config_init(void);

/* 只读访问（永不返回 NULL） */
const ke_cfg_t *ke_config(void);

/*
 * 下面这些 setter 只改内存里的副本，**不落盘**；
 * 改完要调一次 ke_config_save() 才生效到下一次启动。
 * 返回 false 表示参数不合法（太长/为空），此时内存里的值不变。
 */
bool ke_config_set_host(const char *host, int port);
bool ke_config_set_fallback_ip(const char *ip);
bool ke_config_set_device(const char *id);
bool ke_config_set_wifi(const char *ssid, const char *pass);
bool ke_config_set_tls(bool on);
bool ke_config_set_token(const char *token);

/* 音量 / 灯亮度（0-100）。只改内存，和别的 setter 一样要 save 才落盘。 */
bool ke_config_set_volume(int pct);
bool ke_config_set_led(int pct);
int  ke_config_volume(void);
int  ke_config_led(void);

/* 写入 easyflash；返回 false 表示写失败（flash 坏/分区不够） */
bool ke_config_save(void);

/* 十六进制打印内存里的配置和 flash 里读出来的一份（诊断 CRC / 掉配置用） */
void ke_config_dump(void);

/* 清掉 easyflash 里的记录并回落默认值（不自动落盘，调用方自己决定） */
void ke_config_reset(void);

/*
 * 快照/回滚：配网时先备一份，改完试不通就整体恢复。
 * 无屏设备一旦留下半套配置（新 Wi-Fi + 旧令牌）就没法从设备上看出来，
 * 所以配网流程靠这两下保证“要么全成，要么原样”。
 */
void ke_config_snapshot(ke_cfg_t *out);
void ke_config_restore(const ke_cfg_t *in);

/* token 非空 = 已经配对过 */
bool ke_config_claimed(void);

/*
 * TLS 信任锚
 * ----------------------------------------------------------------
 * 优先级：用户上传的根证书（easyflash）> KE_TLS_CA_PEM（ke_local.h）>
 *         内置公网根（ke_ca.c，Let's Encrypt X1+X2）。
 * 一旦是“私有”，就**不会**再回落到公网根（防降级）。
 */
#define KE_CA_MAX 3072
const char *ke_config_ca(void);
bool ke_config_ca_is_private(void);

/* 存/清根证书（PEM，立即写 easyflash）；非法或太长返回 false */
bool ke_config_set_ca(const char *pem);
void ke_config_clear_ca(void);

/* 往串口打一行完整配置（令牌只打前 6 位） */
void ke_config_log(void);
