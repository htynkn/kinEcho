#!/usr/bin/env bash
# 起 KinEcho 服务端。
#
#   KINECHO_ADMIN_PASSWORD='...' ./run.sh          # HTTP :8000（设备 + 本机浏览器调试）
#   KINECHO_ADMIN_PASSWORD='...' ./run.sh --tls    # 再加一个 HTTPS :8443（手机录音必须走这个）
#   PORT=9000 HTTPS_PORT=9443 ./run.sh --tls
#
# 没有口令不会启动：本服务现在设计成要放到公网/自建 VPS 上，
# 共享的默认口令（以前的 dev-token）等于没有防护。
#
# 生成口令：  .venv/bin/python genpass.py
#
# 手机端注意：浏览器只允许在 HTTPS 或 localhost 下调用麦克风，
# 所以局域网用 http://<IP>:8000 打开时"按住说话"会被禁用。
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

PY="$VENV/bin/python"

if [ -z "${KINECHO_ADMIN_PASSWORD:-}" ]; then
    cat >&2 <<'EOF'
!! 缺少 KINECHO_ADMIN_PASSWORD，拒绝启动。

   生成一个：
       .venv/bin/python genpass.py

   然后：
       KINECHO_ADMIN_PASSWORD='刚才生成的口令' ./run.sh --tls
EOF
    exit 1
fi

export KINECHO_DATA_DIR="${KINECHO_DATA_DIR:-$HERE/data}"
PORT="${PORT:-8000}"

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "==> 数据目录: $KINECHO_DATA_DIR"
echo "==> 网页:     http://${IP:-<本机IP>}:$PORT   （第一次打开要输入管理员口令）"
echo "==> 设备:     先登录网页 -> “添加设备”拿配对码 -> 填进设备配网页面"
echo "==> 提示:     KINECHO_ADMIN_PASSWORD 不要写进 git，也不要用短口令"

if [ "$TLS" = "0" ]; then
    export KINECHO_COOKIE_SECURE=0   # 本机 http 调试，cookie 不带 Secure
    exec "$PY" -m uvicorn app:app --host 0.0.0.0 --port "$PORT" --proxy-headers
fi

CERT="${KINECHO_TLS_CERT:-$HERE/certs/cert.pem}"
KEY="${KINECHO_TLS_KEY:-$HERE/certs/key.pem}"
[ -f "$CERT" ] || { echo "!! 找不到证书 $CERT，先跑 tools/gen_cert.sh"; exit 1; }
HTTPS_PORT="${HTTPS_PORT:-8443}"

echo "==> 手机用:   https://${IP:-<本机IP>}:$HTTPS_PORT   （录音需要 HTTPS）"

# 两个 uvicorn 进程共用同一个 data 目录：SQLite 开了 WAL + busy_timeout，
# WAV 文件按消息 id 落盘，互不覆盖。cookie 的 Secure 属性按各自协议给。
KINECHO_COOKIE_SECURE=1 "$PY" -m uvicorn app:app --host 0.0.0.0 --port "$HTTPS_PORT" \
      --ssl-certfile "$CERT" --ssl-keyfile "$KEY" --proxy-headers &
HTTPS_PID=$!
KINECHO_COOKIE_SECURE=0 "$PY" -m uvicorn app:app --host 0.0.0.0 --port "$PORT" \
      --proxy-headers &
HTTP_PID=$!

cleanup() {
    kill "$HTTPS_PID" "$HTTP_PID" 2>/dev/null || true
    wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> 两个服务都起来了（HTTP :$PORT / HTTPS :$HTTPS_PORT），Ctrl-C 一起退出"
wait -n
