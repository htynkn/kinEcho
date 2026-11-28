#!/usr/bin/env python3
"""BK7258 flash 只读诊断工具

不写 flash，安全。可回答：
  1) 芯片能不能进 UART 下载模式（握手）
  2) flash 真实容量是 8MB 还是 16MB（靠地址环绕判断）
  3) 块保护位是否被设上（烧录擦不动的根因）
  4) 指定地址的内容，以及与本地镜像是否一致

用法：
    python3 bk_probe.py                          # 默认读启动区
    python3 bk_probe.py --img path/to/all-app.bin
    python3 bk_probe.py --offsets 0,0xD000,0x20000 --unprotect
"""
import argparse
import sys
import time

try:
    from bk7231tools.serial import BK7231Serial
except ImportError:
    # 本机 bk7231tools 装在 platformio 的 venv 里
    import glob, os
    for p in glob.glob(os.path.expanduser('~/.platformio/penv/lib/python3*/site-packages')):
        sys.path.insert(0, p)
    from bk7231tools.serial import BK7231Serial
from bk7231tools.serial.base.packets import EraseSize

FF = b'\xff' * 0x1000
T0 = time.time()


def log(msg):
    print(f"[{time.time() - T0:7.1f}s] {msg}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', default='/dev/ttyUSB0')
    ap.add_argument('--baud', type=int, default=921600)
    ap.add_argument('--img', default=None, help='本地 all-app.bin，用于比对')
    ap.add_argument('--offsets', default='0,0x8000,0xD000,0x11000,0x20000,0x100000',
                    help='逗号分隔的十六进制地址')
    ap.add_argument('--unprotect', action='store_true', help='清除 flash 块保护位')
    ap.add_argument('--erase-test', action='store_true', help='尝试裸擦除这些地址（会破坏数据）')
    args = ap.parse_args()

    img = open(args.img, 'rb').read() if args.img else None
    if img:
        log(f"本地镜像 {args.img}  {len(img)} 字节")

    s = BK7231Serial(port=args.port, baudrate=115200, link_timeout=600, cmnd_timeout=3.0)
    s.serial.dtr = False
    s.serial.rts = False

    log("等待下载模式握手 (600s) —— 请按板上的 RST 键")
    s.connect()
    log(f"握手成功  flash={s.flash_size}  id={s.flash_id.hex(' ')}  protocol={s.protocol_type}")

    def raw_read(off):
        """绕过 bypass 的地址偏移，按裸地址读"""
        b = s.boot_protection_bypass
        s.boot_protection_bypass = False
        try:
            return s.flash_read_4k(off, crc_check=False)
        finally:
            s.boot_protection_bypass = b

    def raw_erase(off):
        s.flash_erase_checked = True
        try:
            s.flash_erase_block(off, EraseSize.SECTOR_4K)
        finally:
            s.flash_erase_checked = False

    # --- 容量判定 ---
    log("=== 容量判定 (8MB / 16MB) ===")
    try:
        a, b = raw_read(0x0), raw_read(0x800000)
        same = a == b
        log(f"  0x000000 vs 0x800000 : {'相同 -> 8MB（地址环绕）' if same else '不同 -> 可能 >8MB'}")
    except Exception as e:
        log(f"  失败: {type(e).__name__}: {e}")

    # --- 状态寄存器 ---
    log("=== flash 状态寄存器 ===")
    sr1 = None
    for n in (1, 2):
        try:
            v = s.flash_read_sr(size=n)
            log(f"  SR{n} = 0x{v:0{n * 2}X}")
            if n == 1:
                sr1 = v
        except Exception as e:
            log(f"  SR{n} 读失败: {type(e).__name__}: {e}")
    if sr1 is not None:
        bp = (sr1 >> 2) & 0xF
        log(f"  BP[3:0]={bp:04b}  -> {'有块保护（烧录前必须清）' if bp else '无保护'}")

    if args.unprotect:
        log("=== 清除块保护 ===")
        try:
            s.flash_write_sr(0x00, size=1, mask=0xFF)
            s.flash_write_sr(0x00, size=2, mask=0xFFFF)
            log(f"  清除后 SR1=0x{s.flash_read_sr(size=1):02X}")
        except Exception as e:
            log(f"  失败: {type(e).__name__}: {e}")

    # --- 读内容 ---
    log("=== 读取内容 ===")
    for tok in args.offsets.split(','):
        off = int(tok.strip(), 0)
        try:
            d = raw_read(off)
            if img is not None and off + 0x1000 <= len(img):
                exp = img[off:off + 0x1000]
                verdict = "== 镜像一致" if d == exp else (
                    "空白(0xFF)" if d == FF else "!= 镜像不同")
            else:
                verdict = "空白(0xFF)" if d == FF else "有数据"
            log(f"  0x{off:06X}  head={d[:8].hex(' ')}  {verdict}")
        except Exception as e:
            log(f"  0x{off:06X}  读失败: {type(e).__name__}: {e}")

    # --- 擦除测试 ---
    if args.erase_test:
        log("=== 裸擦除测试（会清掉这些地址的数据！）===")
        for tok in args.offsets.split(','):
            off = int(tok.strip(), 0)
            try:
                raw_erase(off)
                after = raw_read(off)
                log(f"  0x{off:06X}  {'擦除成功' if after == FF else '擦不动 head=' + after[:8].hex(' ')}")
            except Exception as e:
                log(f"  0x{off:06X}  异常 {type(e).__name__}: {e}")

    try:
        s.close()
    except Exception:
        pass
    log("探测结束")


if __name__ == '__main__':
    main()
