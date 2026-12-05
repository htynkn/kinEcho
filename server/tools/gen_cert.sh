#!/usr/bin/env bash
# 生成局域网自签证书（让手机浏览器敢开麦克风）
#
#   ./tools/gen_cert.sh              # 自动带上本机所有 IP 和 .local 主机名
#   ./tools/gen_cert.sh 192.168.1.23 # 额外指定 IP
#
# 生成后：
#   server/run.sh --tls              # https://<IP>:8443
#
# 手机第一次打开会提示"不受信任"，需要装一次证书：
#   iPhone: AirDrop / 邮件把 certs/cert.pem 发给手机 -> 设置 -> 已下载描述文件 -> 安装
#           -> 设置 -> 通用 -> 关于本机 -> 证书信任设置 -> 打开对该证书的完全信任
#   Android: 设置 -> 安全 -> 加密与凭据 -> 安装证书 -> CA 证书 -> 选 cert.pem
# 装完重启浏览器，页面就是"安全上下文"，录音可用。
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$HERE/certs"
mkdir -p "$OUT"

IPS="$(hostname -I 2>/dev/null || true)"
HOST="$(hostname 2>/dev/null || echo kinecho)"
SAN="DNS:localhost,DNS:${HOST},DNS:${HOST}.local,IP:127.0.0.1"
for ip in $IPS ${*:-}; do
    [ -n "$ip" ] && SAN="$SAN,IP:$ip"
done

echo "==> SAN: $SAN"
openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
    -keyout "$OUT/key.pem" -out "$OUT/cert.pem" \
    -subj "/CN=kinecho-local" \
    -addext "subjectAltName=$SAN" \
    -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign" \
    -addext "extendedKeyUsage=serverAuth" 2>/dev/null

chmod 600 "$OUT/key.pem"
echo "==> 已生成 $OUT/cert.pem / key.pem"
echo "==> 手机装好证书后跑: server/run.sh --tls"
