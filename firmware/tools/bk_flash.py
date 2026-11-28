#!/usr/bin/env python3
"""KinEcho BK7258 UART 烧录器（带时间戳日志）

流程：
  1) 握手进 ROM 下载模式
  2) 清除 SPI flash 块保护位（SR1/SR2 = 0）  <- 关键，否则低地址区擦不动
  3) 提升波特率到 921600
  4) 64K 块擦除
  5) 4K 块写入 + 逐块 CRC 校验
  6) 重启

镜像：all-app.bin（0x0 起始原始 flash 内容，含 bootloader + CP + AP）
"""
import sys, time

try:
    from bk7231tools.serial import BK7231Serial
except ImportError:
    # 本机 bk7231tools 装在 platformio 的 venv 里
    import glob, os
    for p in glob.glob(os.path.expanduser('~/.platformio/penv/lib/python3*/site-packages')):
        sys.path.insert(0, p)
    from bk7231tools.serial import BK7231Serial
from bk7231tools.serial.base.packets import EraseSize

IMG = sys.argv[1] if len(sys.argv) > 1 else \
    '/home/htynkn/armino/bk_avdk_smp/projects/kinecho_check/build/bk7258/kinecho_check/package/all-app.bin'
PORT = '/dev/ttyUSB0'

T0 = time.time()
log = open('/tmp/bk_flash.log', 'w', buffering=1)
def logf(m):
    log.write(f"[{time.time()-T0:7.1f}s] {m}\n")
    print(f"[{time.time()-T0:7.1f}s] {m}", flush=True)

raw = open(IMG, 'rb').read()
SIZE = (len(raw) + 0xFFF) & ~0xFFF
data = raw + b'\xff' * (SIZE - len(raw))
logf(f"镜像 {IMG}")
logf(f"      {len(raw)} 字节 -> 补齐 {SIZE} (0x{SIZE:X})")

s = BK7231Serial(port=PORT, baudrate=115200, link_timeout=600, cmnd_timeout=3.0)
s.serial.dtr = False
s.serial.rts = False

logf("等待下载模式握手 (600s) —— 若已进下载模式会立即连上，否则请按 RST")
s.connect()
logf(f"握手成功  flash={s.flash_size}  id={s.flash_id.hex(' ')}")

# ---- 1) 解除 flash 块保护 ----
sr_before = s.flash_read_sr(size=1)
logf(f"flash 状态寄存器 SR1=0x{sr_before:02X}  BP[3:0]={(sr_before>>2)&0xF:04b}")
if sr_before:
    s.flash_write_sr(0x00, size=1, mask=0xFF)
    s.flash_write_sr(0x00, size=2, mask=0xFFFF)
    sr_after = s.flash_read_sr(size=1)
    logf(f"清除块保护 -> SR1=0x{sr_after:02X} {'OK' if sr_after == 0 else '未清零!'}")
else:
    logf("块保护本来就是关的，跳过")

# ---- 2) 提升波特率（逐档尝试，选最高可用值）----
# 实测 921600 稳；2M / 1.5M 能不能用取决于线长和 CH340 质量，失败自动回退。
for BAUD in (2000000, 1500000, 921600):
    try:
        logf(f"尝试波特率 {BAUD} ...")
        s.set_baudrate(BAUD)
        if not s.wait_for_link(3.0):
            raise RuntimeError("切换后无响应")
        logf(f"波特率 {BAUD} 生效")
        break
    except Exception as e:
        logf(f"   {BAUD} 不可用 ({type(e).__name__})")
        s.serial.baudrate = 115200
        if not s.wait_for_link(3.0):
            logf("!! 回退 115200 仍无响应，中止（按 RST 重来）")
            sys.exit(2)
else:
    logf("继续用 115200（会很慢）")

if s.flash_size and SIZE > s.flash_size:
    logf(f"!! 镜像 {SIZE} 超过 flash {s.flash_size}")
    sys.exit(3)

# ---- 3) 擦除 ----
t = time.time()
s.flash_erase_checked = True          # 跳过 CRC 校验分支，直接发擦除命令
n = 0
for off in range(0, SIZE, 0x10000):
    s.flash_erase_block(off, EraseSize.BLOCK_64K)
    n += 1
    logf(f"   擦除 64K @ 0x{off:06X}  ({n}/{ (SIZE+0xFFFF)//0x10000 })")
s.flash_erase_checked = False
logf(f"擦除完成 {n} 块，用时 {time.time()-t:.1f}s")

# ---- 4) 写入 ----
t = time.time()
done = 0
for off in range(0, SIZE, 0x1000):
    s.flash_write_4k(off, data[off:off+0x1000])   # crc_check=True 默认逐块校验
    done += 0x1000
    if done % 0x20000 == 0 or done == SIZE:
        el = time.time() - t
        eta = el / done * (SIZE - done) if done else 0
        logf(f"   写入 0x{done:06X}  {done*100//SIZE:3d}%  已用 {el:.1f}s  剩余 ~{eta:.0f}s")
logf(f"写入完成并逐块 CRC 校验通过，用时 {time.time()-t:.1f}s")

# ---- 5) 重启 ----
try:
    s.reboot_chip()
    logf("已发送重启命令")
except Exception as e:
    logf(f"重启命令异常（可手动按 RST）: {e}")
finally:
    try: s.close()
    except Exception: pass
    logf(f"烧录结束 ✅  总用时 {time.time()-T0:.1f}s")
    log.close()
