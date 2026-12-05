#!/usr/bin/env bash
# 编译 KinEcho 固件（AP + CP 双核），可选地立即烧录
#
# 用法：
#   ./build.sh              # 编译
#   ./build.sh flash        # 编译 + 烧录（烧录时按板上 RST）
#   ./build.sh sync         # 只把仓库工程同步到 SDK，不编译
#
# 依赖：见 ../README.md 第 1 节（SDK + gcc-arm 10.3-2021.10 + python 依赖）

set -euo pipefail

SDK_DIR="${SDK_DIR:-$HOME/armino/bk_avdk_smp}"
TOOLCHAIN="${TOOLCHAIN_DIR:-$HOME/armino/toolchain/gcc-arm-none-eabi-10.3-2021.10/bin}"
HERE="$(cd "$(dirname "$0")" && pwd)"        # firmware/tools
SRC="$(cd "$HERE/.." && pwd)/kinecho_check"  # 仓库里的工程（ap/ + cp/ + partitions/）
PROJ="$SDK_DIR/projects/kinecho_check"

[ -d "$SDK_DIR" ] || { echo "!! 找不到 SDK: $SDK_DIR"; exit 1; }
[ -d "$SRC" ]     || { echo "!! 找不到固件工程: $SRC"; exit 1; }

# SDK 的构建脚本用 `python3`（依赖装在 /usr/bin/python3 的 --user 下，见 README 1.3）。
# 如果当前 shell 出于别的原因把别的 venv 排在前面（例如 platformio penv），会报
# ModuleNotFoundError: click_option_group。这里用一个临时目录把它钉到 /usr/bin/python3。
# 注意：这个 shim 必须放在固定路径。CMake 会把 python 解释器路径缓存进 build/，
# 用 mktemp 的话下次 ninja 就会执行一个已经不存在的 /tmp/xxx/python3。
SHIM="${KE_PY_SHIM:-$HOME/.cache/kinecho/toolshim}"
mkdir -p "$SHIM"
[ -e "$SHIM/python3" ] || ln -sf /usr/bin/python3 "$SHIM/python3"
export PATH="$SHIM:$PATH"

# 1) 首次：从 SDK 模板建工程（顺带拿到 sub.bin 等二进制）
if [ ! -d "$PROJ" ]; then
    echo "==> 初始化 $PROJ（模板 projects/app）"
    cp -a "$SDK_DIR/projects/app" "$PROJ"
    rm -rf "$PROJ/build"
fi

# 2) 仓库 -> SDK 工程单向同步。build/ 与 sub.bin 保留（后者是二进制，不入库）
echo "==> 同步 $SRC -> $PROJ"
rsync -a --delete \
      --exclude 'build/' \
      --exclude 'cp/config/bk7258/sub.bin' \
      --exclude 'cp/config/bk7257/sub.bin' \
      "$SRC"/ "$PROJ"/

# 私密配置不进 git：没有就提醒一句，但不阻止编译。
# 设备这时是“待配对”状态，用串口 `kinecho host/wifi/claim` 配就行。
if [ ! -f "$SRC/ap/ke_local.h" ]; then
    echo "==> 提示：没有 ap/ke_local.h，按空默认值编译（串口可配）"
    echo "    想预置 Wi-Fi/地址：cp ap/ke_local.h.example ap/ke_local.h 然后填值"
fi

# ke_local.h 是 __has_include 引入的，ninja 的依赖文件里没有它：
# 新建/删除/修改这个文件不会自动重编。把唯一 include 它的源文件碰一下，
# 代价是一个文件重编，换来“改了配置一定生效”。
touch "$PROJ/ap/ke_config.c"

# AP 侧 bluetooth.c 还在用被 #if 0 关掉的老 RF API（见 tools/sdk_patch.py 注释）。
# SDK 不在仓库里，补丁必须每次都检查一遍；幂等，打过就跳过。
"$HERE/sdk_patch.py" "$SDK_DIR"

for chip in bk7258 bk7257; do
    if [ ! -f "$PROJ/cp/config/$chip/sub.bin" ] \
       && [ -f "$SDK_DIR/projects/app/cp/config/$chip/sub.bin" ]; then
        cp "$SDK_DIR/projects/app/cp/config/$chip/sub.bin" "$PROJ/cp/config/$chip/"
        echo "==> 补上 $chip/sub.bin（来自 SDK 模板）"
    fi
done

if [ "${1:-}" = "sync" ]; then
    echo "==> 已同步，未编译"
    exit 0
fi

# 3) 编译
echo "==> 编译 kinecho_check (toolchain: $TOOLCHAIN)"
cd "$PROJ"
make bk7258 COMPILER_TOOLCHAIN_PATH="$TOOLCHAIN"

BIN="$PROJ/build/bk7258/kinecho_check/package/all-app.bin"
echo "==> 产物: $BIN"
ls -l "$BIN"

# 4) 关键配置核对：32K 时钟不能抢 GPIO8/9（DMIC CLK/DAT）
echo "==> 配置核对"
CP_CFG="$PROJ/build/bk7258/kinecho_check/bk7258/config/sdkconfig.h"
AP_CFG="$PROJ/build/bk7258/kinecho_check/bk7258_ap/config/sdkconfig.h"
for f in "$CP_CFG" "$AP_CFG"; do
    tag=$([ "$f" = "$CP_CFG" ] && echo CP || echo AP)
    printf '   %s:' "$tag"
    for sym in EXTERN_32K EXTERN_32K_PIN_MULT LPO_MP_A_FORCE_USE_EXT32K LPO_SRC_26M32K AUDIO_DMIC I2S; do
        if grep -q "^#define CONFIG_${sym} 1" "$f"; then printf ' %s=Y' "$sym"
        else printf ' %s=n' "$sym"; fi
    done
    echo
done

if [ "${1:-}" = "flash" ]; then
    # pyserial 装在 platformio 的 venv 里
    PY="${FLASH_PYTHON:-$HOME/.platformio/penv/bin/python3}"
    [ -x "$PY" ] || PY=/usr/bin/python3
    echo "==> 开始烧录，请准备按板上的 RST 键"
    exec "$PY" "$HERE/bk_flash.py" "$BIN"
fi
