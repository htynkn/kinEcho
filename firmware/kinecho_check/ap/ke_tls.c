// SPDX-License-Identifier: Apache-2.0
#include "bk_private/bk_init.h"
#include <components/system.h>
#include <os/os.h>
#include <os/mem.h>
#include <os/str.h>
#include <errno.h>

#include "lwip/sockets.h"
#include "mbedtls/ssl.h"
#include "mbedtls/entropy.h"
#include "mbedtls/ctr_drbg.h"
#include "mbedtls/x509_crt.h"

#include "kinecho_config.h"
#include "ke_config.h"
#include "ke_tls.h"

#define TAG "KE-TLS"

#define KE_TLS_HANDSHAKE_RETRY_MS 10

/* 刻意用静态：设备永远只有一个连接，避免反复 malloc 4 KB×2 的 SSL 缓冲 */
static mbedtls_ssl_context     s_ssl;
static mbedtls_ssl_config      s_conf;
static mbedtls_x509_crt        s_ca;
static mbedtls_ctr_drbg_context s_drbg;
static mbedtls_entropy_context s_entropy;

static int  s_fd = -1;
static bool s_active;
static int  s_last_err;

/* ---------------------------------------------------------------- 回调 */

/*
 * mbedtls 的 BIO 回调。socket 上是 SO_RCVTIMEO/SO_SNDTIMEO 的小超时，
 * 超时（EAGAIN）就返回 WANT_*，让上层循环能回去看按键。
 */
static int tls_send_cb(void *ctx, const unsigned char *buf, size_t len)
{
	int fd = *(int *)ctx;
	int n = send(fd, buf, len, 0);
	if (n >= 0) {
		return n;
	}
	if (errno == EAGAIN || errno == EWOULDBLOCK) {
		return MBEDTLS_ERR_SSL_WANT_WRITE;
	}
	return MBEDTLS_ERR_SSL_INTERNAL_ERROR;
}

static int tls_recv_cb(void *ctx, unsigned char *buf, size_t len)
{
	int fd = *(int *)ctx;
	int n = recv(fd, buf, len, 0);
	if (n > 0) {
		return n;
	}
	if (n == 0) {
		return MBEDTLS_ERR_SSL_CONN_EOF;    /* 对端关连接 */
	}
	if (errno == EAGAIN || errno == EWOULDBLOCK) {
		return MBEDTLS_ERR_SSL_WANT_READ;
	}
	return MBEDTLS_ERR_SSL_INTERNAL_ERROR;
}

/* ---------------------------------------------------------------- 信任锚 */

static const char *ca_source_name(void)
{
	return ke_config_ca_is_private() ? "用户上传的根证书" : "内置 Let's Encrypt 根";
}

static int load_trust_anchor(void)
{
	const char *pem = ke_config_ca();
	int len = os_strlen(pem);
	if (len <= 0) {
		KE_LOG("没有可用的信任锚\r\n");
		return -1;
	}

	/* 注意：mbedtls 要求长度**包含结尾的 '\0'**，少一个字节会解析失败 */
	int rc = mbedtls_x509_crt_parse(&s_ca, (const unsigned char *)pem, len + 1);
	if (rc != 0) {
		KE_LOG("解析根证书失败：-0x%04x（%d 字节，来源：%s）\r\n", -rc, len, ca_source_name());
		return rc;
	}
	KE_LOG("信任锚：%s（%d 字节）\r\n", ca_source_name(), len);
	return 0;
}

/* ---------------------------------------------------------------- 握手 */

int ke_tls_begin(int fd, const char *host, int (*abort_cb)(void), uint32_t timeout_ms)
{
	s_last_err = 0;
	s_fd = fd;

	mbedtls_ssl_init(&s_ssl);
	mbedtls_ssl_config_init(&s_conf);
	mbedtls_x509_crt_init(&s_ca);
	mbedtls_ctr_drbg_init(&s_drbg);
	mbedtls_entropy_init(&s_entropy);

	int rc;

	/* 设备有硬件随机源（MBEDTLS_ENTROPY_HARDWARE_ALT），pers 只是加一份盐 */
	static const char pers[] = "kinecho";
	rc = mbedtls_ctr_drbg_seed(&s_drbg, mbedtls_entropy_func, &s_entropy,
	                           (const unsigned char *)pers, sizeof(pers) - 1);
	if (rc != 0) {
		KE_LOG("ctr_drbg_seed 失败：-0x%04x\r\n", -rc);
		goto fail;
	}

	rc = mbedtls_ssl_config_defaults(&s_conf, MBEDTLS_SSL_IS_CLIENT,
	                                 MBEDTLS_SSL_TRANSPORT_STREAM,
	                                 MBEDTLS_SSL_PRESET_DEFAULT);
	if (rc != 0) {
		KE_LOG("ssl_config_defaults 失败：-0x%04x\r\n", -rc);
		goto fail;
	}

	mbedtls_ssl_conf_rng(&s_conf, mbedtls_ctr_drbg_random, &s_drbg);

	/* SDK 的 mbedtls 只编译了 TLS 1.2（mbedtls_custom_config_file.h），显式钉一下 */
	mbedtls_ssl_conf_min_version(&s_conf, MBEDTLS_SSL_MAJOR_VERSION_3,
	                             MBEDTLS_SSL_MINOR_VERSION_3);

	rc = load_trust_anchor();
	if (rc != 0) {
		goto fail;
	}
	mbedtls_ssl_conf_ca_chain(&s_conf, &s_ca, NULL);
	mbedtls_ssl_conf_authmode(&s_conf, MBEDTLS_SSL_VERIFY_REQUIRED);

	rc = mbedtls_ssl_setup(&s_ssl, &s_conf);
	if (rc != 0) {
		KE_LOG("ssl_setup 失败：-0x%04x（可能是内存不够）\r\n", -rc);
		goto fail;
	}

	/* 域名 → 发 SNI 并校验证书里的域名；
	 * 直接填 IP 的场合（局域网自建 CA）没有 SNI，也不做域名匹配，
	 * 此时安全性完全由"链落到我 pin 的根"保证。 */
	ip_addr_t tmp_ip;
	if (!ipaddr_aton(host, &tmp_ip)) {
		rc = mbedtls_ssl_set_hostname(&s_ssl, host);
		if (rc != 0) {
			KE_LOG("set_hostname 失败：-0x%04x\r\n", -rc);
			goto fail;
		}
	} else {
		KE_LOG("目标地址是 IP，不发 SNI、不做域名匹配（依赖根证书 pinning）\r\n");
	}

	mbedtls_ssl_set_bio(&s_ssl, &s_fd, tls_send_cb, tls_recv_cb, NULL);

	KE_LOG("TLS 握手开始：%s\r\n", host);
	uint32_t start = rtos_get_time();
	while ((rc = mbedtls_ssl_handshake(&s_ssl)) != 0) {
		if (rc != MBEDTLS_ERR_SSL_WANT_READ && rc != MBEDTLS_ERR_SSL_WANT_WRITE) {
			KE_LOG("握手失败：-0x%04x %s\r\n", -rc, ke_tls_error(rc));
			s_last_err = rc;
			goto fail;
		}
		if (abort_cb && abort_cb()) {
			KE_LOG("握手被按键打断\r\n");
			s_last_err = KE_TLS_AGAIN;
			goto fail;
		}
		if (rtos_get_time() - start > timeout_ms) {
			KE_LOG("握手超时（%u ms）\r\n", timeout_ms);
			s_last_err = KE_TLS_AGAIN;
			goto fail;
		}
		rtos_delay_milliseconds(KE_TLS_HANDSHAKE_RETRY_MS);
	}

	uint32_t cost = rtos_get_time() - start;
	KE_LOG("TLS 已建立（%u ms，%s）\r\n", cost, mbedtls_ssl_get_ciphersuite(&s_ssl));
	s_active = true;
	return 0;

fail:
	ke_tls_end();
	return s_last_err ? s_last_err : -1;
}

/* ---------------------------------------------------------------- 收发 */

int ke_tls_send(const void *buf, int len)
{
	if (!s_active) {
		return -1;
	}
	int rc = mbedtls_ssl_write(&s_ssl, (const unsigned char *)buf, len);
	if (rc > 0) {
		return rc;
	}
	if (rc == MBEDTLS_ERR_SSL_WANT_READ || rc == MBEDTLS_ERR_SSL_WANT_WRITE) {
		return KE_TLS_AGAIN;
	}
	s_last_err = rc;
	return rc;
}

int ke_tls_recv(void *buf, int len)
{
	if (!s_active) {
		return -1;
	}
	int rc = mbedtls_ssl_read(&s_ssl, (unsigned char *)buf, len);
	if (rc > 0) {
		return rc;
	}
	if (rc == 0 || rc == MBEDTLS_ERR_SSL_CONN_EOF
	    || rc == MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY) {
		return 0;                       /* 对端正常关闭 */
	}
	if (rc == MBEDTLS_ERR_SSL_WANT_READ || rc == MBEDTLS_ERR_SSL_WANT_WRITE) {
		return KE_TLS_AGAIN;
	}
	s_last_err = rc;
	return rc;
}

void ke_tls_end(void)
{
	if (s_active) {
		/* 尽力发 close_notify，失败也无所谓：下面 socket 会被对端/我们直接关掉 */
		(void)mbedtls_ssl_close_notify(&s_ssl);
	}
	mbedtls_ssl_free(&s_ssl);
	mbedtls_ssl_config_free(&s_conf);
	mbedtls_x509_crt_free(&s_ca);
	mbedtls_ctr_drbg_free(&s_drbg);
	mbedtls_entropy_free(&s_entropy);
	s_active = false;
	s_fd = -1;
}

/* ---------------------------------------------------------------- 错误 */

const char *ke_tls_error(int rc)
{
	switch (rc) {
	case 0:                                          return "ok";
	case KE_TLS_AGAIN:                               return "被按键打断或超时";
	case MBEDTLS_ERR_X509_CERT_VERIFY_FAILED:        return "证书校验失败：服务器证书链不落到设备 pin 的根";
	case MBEDTLS_ERR_SSL_BAD_CERTIFICATE:            return "服务器证书有问题";
	case MBEDTLS_ERR_SSL_FATAL_ALERT_MESSAGE:        return "服务器握手告警（多半是协议版本/密码套件不匹配）";
	case MBEDTLS_ERR_SSL_NO_APPLICATION_PROTOCOL:     return "ALPN 协商失败";
	case MBEDTLS_ERR_SSL_CONN_EOF:                   return "握手期间连接被关闭";
	case MBEDTLS_ERR_SSL_WANT_READ:                  return "等待读（超时）";
	case MBEDTLS_ERR_SSL_WANT_WRITE:                 return "等待写（超时）";
	case MBEDTLS_ERR_SSL_ALLOC_FAILED:               return "内存不足（SSL 缓冲分配失败）";
	default:                                         return "TLS 错误";
	}
}
