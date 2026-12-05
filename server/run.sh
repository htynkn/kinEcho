#!/usr/bin/env bash
# 起 KinEcho 服务端。
#
#   ./run.sh                                      # HTTP :8000（设备 + 本机浏览器调试）
#   ./run.sh --tls                                # 再加一个 HTTPS :8443（手机录音必须走这个）
#   KINECHO_ADMIN_PASSWORD='...' ./run.sh --tls   # 显式指定口令（不写 .env.local）
#   PORT=9000 HTTPS_PORT=9443 ./run.sh --tls
#
# 口令从哪来：优先环境变量，其次 server/.env.local，都没有就自动生成一个
# （写进 .env.local，权限 600，已被 .gitignore 忽略）。
# 生产环境要“不给口令就不启动”：KINECHO_NO_AUTOGEN=1 ./run.sh --tls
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

# 本地口令：优先读 .env.local（已 gitignore），没有就生成一个。
# 生产环境想强制“不给口令就不启动”：设 KINECHO_NO_AUTOGEN=1。
ENV_FILE="$HERE/.env.local"
if [ -f "$ENV_FILE" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$ENV_FILE"
    set +a
    echo "==> 已加载 $ENV_FILE"
fi

if [ -z "${KINECHO_ADMIN_PASSWORD:-}" ]; then
    if [ "${KINECHO_NO_AUTOGEN:-0}" = "1" ]; then
        cat >&2 <<'EOF'
!! 缺少 KINECHO_ADMIN_PASSWORD，且 KINECHO_NO_AUTOGEN=1，拒绝启动。

   生成一个：  .venv/bin/python genpass.py
   然后：      KINECHO_ADMIN_PASSWORD='...' ./run.sh --tls
EOF
        exit 1
    fi
    GENERATED="$("$VENV/bin/python" genpass.py)"
    printf 'KINECHO_ADMIN_PASSWORD=%s\n' "$GENERATED" > "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    export KINECHO_ADMIN_PASSWORD="$GENERATED"
    cat <<EOF
==> 首次启动：已生成管理员口令并写入 server/.env.local（已 gitignore，权限 600）

        $GENERATED

    手机登录用这串。要换口令就改 .env.local（改完重启），丢了口令就没法登网页了。
EOF
fi

export KINECHO_DATA_DIR="${KINECHO_DATA_DIR:-$HERE/data}"
PORT="${PORT:-8000}"

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "==> 数据目录: $KINECHO_DATA_DIR"
echo "==> 网页:     http://${IP:-<本机IP>}:$PORT   （第一次打开要输入管理员口令）"
echo "==> 设备:     先登录网页 -> “添加设备”拿配对码 -> 填进设备配网页面 / 串口 kinecho claim"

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
