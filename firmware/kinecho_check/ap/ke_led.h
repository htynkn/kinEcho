// SPDX-License-Identifier: Apache-2.0
/*
 * WS2812B 单灯驱动 + 状态灯效
 *
 * 关键：为什么不用 GPIO 位翻转
 * ------------------------------------------------------------------
 * BK7258 的 GPIO 配置寄存器（0x44000400 + n*4）挂在**慢速 AON 总线**上，
 * 一次读-改-写要上百个 CPU 周期，实测翻转上限只有约 416 kHz（见
 * firmware/README.md §7.3）。而 WS2812B 要求：
 *   每 bit 1.25 µs（800 kHz），T0H≈0.4 µs / T1H≈0.8 µs，容差 ±150 ns。
 * 软件翻转出来的高电平一律过长，LED 会把每个 bit 都当成 1 ——
 * 结果就是 R=G=B=255 的"白灯常亮"。
 *
 * 正确做法：P16 的第二功能是 SPI0_MOSI，借 SPI 移位器产生波形。
 * 每个 WS2812 bit 用 3 个 SPI bit 编码：
 *   '0' -> 100   （高 0.42 µs / 低 0.83 µs）
 *   '1' -> 110   （高 0.83 µs / 低 0.42 µs）
 * SCK = 2.4 MHz 时正好落在 WS2812B 的窗口里，24 bit → 72 bit → 9 字节，
 * 再一次 0x00 把 MOSI 收尾拉低，最后保持低电平 >50 µs 锁存。
 * 好处：不关中断、不受 XIP cache 影响、时序完全由硬件保证。
 *
 * 灯效语义（单灯，颜色 × 节奏必须互不混淆）：
 *   琥珀慢闪 1 Hz  —— 正在连 Wi-Fi / 断网重连
 *   琥珀三闪 2 s  —— 还没配对（需要串口 `kinecho claim <配对码>`）
 *   红 常亮         —— 正在录音（KEY1 按住）
 *   绿 呼吸 2.4 s  —— 有没听的留言
 *   绿 常亮         —— 正在播放
 *   红 双闪 1.4 s  —— 出错（上传失败 / 服务端连不上）
 *   绿 单闪 150 ms —— 操作反馈（比如"没有新消息"）
 */
#pragma once

#include <stdint.h>

typedef enum {
	KE_LED_OFF = 0,
	KE_LED_WIFI,     /* 琥珀慢闪：连 Wi-Fi */
	KE_LED_SETUP,    /* 琥珀三闪：还没配对，等配网 */
	KE_LED_REC,      /* 红常亮：录音中 */
	KE_LED_NEW,      /* 绿呼吸：有新留言 */
	KE_LED_PLAY,     /* 绿常亮：播放中 */
	KE_LED_ERROR,    /* 红双闪：出错 */
} ke_led_state_t;

/* 初始化 SPI0（P16=SPI0_MOSI）并熄灭灯，必须在使用前调用一次 */
void ke_led_init(void);

/* 切换状态（可从任意任务调用，只写一个 volatile 变量） */
void ke_led_set_state(ke_led_state_t st);

/* 亮度（0-100，立即生效）：所有灯效按这个比例缩放，0 = 全灭 */
void ke_led_set_brightness(int pct);
int  ke_led_brightness(void);

/* 单次闪烁反馈，之后自动回到当前状态（网络收发不改灯，出错只闪一次，不连续闪） */
void ke_led_flash_green(void);
void ke_led_flash_red(void);

/* 灯效任务：20 ms 一拍，由 ap_main.c 在启动时创建 */
void ke_led_task(void *arg);
