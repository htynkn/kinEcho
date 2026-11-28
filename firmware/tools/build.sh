#!/bin/bash
# 编译 KinEcho 验焊固件，然后可选地立即烧录
#
# 用法：
#   ./build.sh              # 只编译
#   ./build.sh flash        # 编译 + 烧录（烧录时会提示按 RST）
#
# 依赖：见 ../README.md 第 1 节（SDK + gcc-arm 10.3-2021.10 + python 依赖）

set -e

SDK_DIR="${SDK_DIR:-$HOME/armino/bk_avdk_smp}"
TOOLCHAIN="${TOOLCHAIN_DIR:-$HOME/armino/toolchain/gcc-arm-none-eabi-10.3-2021.10/bin}"
PROJ="$SDK_DIR/projects/kinecho_check"
HERE="$(cd "$(dirname "$0")" && pwd)"

if [ ! -d "$PROJ" ]; then
    echo "!! 找不到工程目录 $PROJ"
    echo "   先建工程副本并打开 DMIC："
    echo "   cp -a \$SDK_DIR/projects/app \$PROJ && rm -rf \$PROJ/build"
    echo "   sed -i 's/^# CONFIG_AUDIO_DMIC is not set/CONFIG_AUDIO_DMIC=y/' \$PROJ/ap/config/bk7258_ap/config"
    exit 1
fi

# 把本仓库里的源码同步到 SDK 工程
cp "$HERE/../kinecho_check/ap/ap_main.c" "$PROJ/ap/ap_main.c"

echo "==> 编译 kinecho_check (toolchain: $TOOLCHAIN)"
cd "$PROJ"
make bk7258 COMPILER_TOOLCHAIN_PATH="$TOOLCHAIN"

BIN="$PROJ/build/bk7258/kinecho_check/package/all-app.bin"
echo "==> 产物: $BIN"
ls -l "$BIN"

if [ "$1" = "flash" ]; then
    echo "==> 开始烧录，请准备按板上的 RST 键"
    exec /home/htynkn/.platformio/penv/bin/python3 "$HERE/bk_flash.py" "$BIN"
fi
