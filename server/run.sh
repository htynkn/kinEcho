#!/usr/bin/env bash
# 起 KinEcho 服务端。
#
#   ./run.sh                  # 只开 HTTP :8000（设备用这个；本机 localhost 调试也能录音）
#   ./run.sh --tls            # 同时开 HTTP :8000 + HTTPS :8443
#                             #   设备 → http://<IP>:8000（不需要证书）
#                             #   手机 → https://<IP>:8443（浏览器才给麦克风权限）
#   PORT=9000 HTTPS_PORT=9443 ./run.sh --tls
#   KINECHO_TOKEN=xxxx ./run.sh
#
# 手机端注意：浏览器只允许在 HTTPS 或 localhost 下调用麦克风。
# 局域网用 http 打开时"按住说话"会被禁用，所以手机页面要走 https。
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"

TLS=0
[ "${1:-}" = "--tls" ] && TLS=1

VENV="${KINECHO_VENV:-$HERE/.venv}"
if [ ! -x "$VENV/bin/python" ]; then
    echo "==> 创建虚拟环境 $VENV"
    if command -v uv >/dev/null 2>&1; then
        uv venv --python 3.12 "$VENV" -q
        uv pip install -q --python "$VENV/bin/python" -r requirements.txt
    else
        python3 -m venv "$VENV"
        "$VENV/bin/pip" install -q -r requirements.txt
    fi
fi

export KINECHO_DATA_DIR="${KINECHO_DATA_DIR:-$HERE/data}"
export KINECHO_TOKEN="${KINECHO_TOKEN:-dev-token}"
PORT="${PORT:-8000}"

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "==> 数据目录: $KINECHO_DATA_DIR"
echo "==> 口令:     ${KINECHO_TOKEN}  （手机上输入这个）"
echo "==> 设备用:   http://${IP:-<本机IP>}:$PORT"

PY="$VENV/bin/python"

if [ "$TLS" = "0" ]; then
    echo "==> 手机用:   http://${IP:-<本机IP>}:$PORT  （手机录音需要 HTTPS，请加 --tls）"
    exec "$PY" -m uvicorn app:app --host 0.0.0.0 --port "$PORT"
fi

CERT="${KINECHO_TLS_CERT:-$HERE/certs/cert.pem}"
KEY="${KINECHO_TLS_KEY:-$HERE/certs/key.pem}"
[ -f "$CERT" ] || { echo "!! 找不到证书 $CERT，先跑 tools/gen_cert.sh"; exit 1; }
HTTPS_PORT="${HTTPS_PORT:-8443}"

echo "==> 手机用:   https://${IP:-<本机IP>}:$HTTPS_PORT"

# 两个 uvicorn 进程共用同一个 data 目录：SQLite 已开 WAL + busy_timeout，
# WAV 文件按消息 id 落盘，互不覆盖。
"$PY" -m uvicorn app:app --host 0.0.0.0 --port "$HTTPS_PORT" \
      --ssl-certfile "$CERT" --ssl-keyfile "$KEY" &
HTTPS_PID=$!
"$PY" -m uvicorn app:app --host 0.0.0.0 --port "$PORT" &
HTTP_PID=$!

cleanup() {
    kill "$HTTPS_PID" "$HTTP_PID" 2>/dev/null || true
    wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> 两个服务都起来了（HTTP :$PORT / HTTPS :$HTTPS_PORT），Ctrl-C 一起退出"
wait -n
