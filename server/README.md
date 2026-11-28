# KinEcho 服务端

家庭局域网里跑的一个小服务：**设备（孩子）按住说话 → 上传到这里；手机网页听；手机说话 → 设备来取**。
只有 FastAPI + SQLite + 一个静态网页，没有外部依赖、没有云服务。

```
┌──────────────┐   POST WAV / 长轮询 / 下载 / 回执    ┌────────────────────────┐
│  BK7258 设备  │ ─────────────────────────────────▶ │  server/  (本机 :8000)  │
│  KEY1 录音    │ ◀───────────────────────────────── │  SQLite + data/*.wav    │
└──────────────┘        待播留言 + WAV              └───────────┬────────────┘
                                                                │ 同一个 HTTP 服务
                                                     ┌──────────▼────────────┐
                                                     │ 手机浏览器（H5 网页）  │
                                                     │ 按住说话 / 播放 / 删除 │
                                                     └───────────────────────┘
```

## 1. 跑起来

```bash
cd server
./run.sh                      # 首次会自动建 .venv 装依赖，然后监听 0.0.0.0:8000
```

打开 `http://<本机 IP>:8000`，输入口令（默认 `dev-token`）即可。

环境变量（都有默认值，家用一般不用改）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `KINECHO_DATA_DIR` | `server/data` | SQLite + WAV 存放目录 |
| `KINECHO_TOKEN` | `dev-token` | 网页与设备共用的口令 |
| `KINECHO_WEB_TOKEN` / `KINECHO_DEVICE_TOKEN` | 同上 | 想给设备单独发口令时用 |
| `KINECHO_DEVICE_ID` | `kinecho` | 默认设备名，要和固件里的 `KE_DEVICE_ID` 一致 |
| `PORT` | `8000` | `run.sh` 用的端口 |
| `KINECHO_HOST` | `0.0.0.0` | 直接 `python app.py` 时的监听地址 |

> **换口令**：`KINECHO_TOKEN=your-secret ./run.sh`，然后改固件 `kinecho_config.h` 的 `KE_TOKEN` 重新烧录。

## 2. 手机录音必须是 HTTPS（重要）

浏览器只允许在 **HTTPS 或 localhost** 下调用麦克风。用 `http://192.168.x.x:8000` 打开时，
"按住说话"会被禁用（页面会提示），只能上传 WAV 文件。

两种解法：

```bash
# 方案 A：局域网自签证书（推荐）
server/tools/gen_cert.sh          # 生成 certs/cert.pem（SAN 里带上本机局域网 IP）
server/run.sh --tls               # https://<IP>:8443
```

手机第一次打开会提示证书不受信任，按 `tools/gen_cert.sh` 打印的说明把 `certs/cert.pem`
装成受信任证书（iPhone：设置 → 已下载描述文件 → 安装 → 再到"关于本机 → 证书信任设置"里打开；
Android：设置 → 安全 → 安装 CA 证书），之后页面就是"安全上下文"，录音可用。

```bash
# 方案 B：真域名 + 正规证书（家里有域名/frp 时）
Caddy/Nginx 反代到 8000 即可，记得把口令和路径透传。
```

只想先验证链路、不折腾证书的话：在电脑上开 `http://localhost:8000` 录音也完全可用。

## 3. 目录与数据

```
server/
├── app.py          HTTP 接口 + 鉴权（FastAPI）
├── store.py        SQLite 表结构 + WAV 头解析
├── static/         手机网页（index.html / app.js / style.css）
├── tools/
│   ├── sim_device.py   在电脑上顶替设备跑协议
│   └── gen_cert.sh     生成局域网自签证书
├── tests/test_api.py   接口测试（pytest）
└── data/           运行后生成：kinecho.db + <device>/<id>.wav
```

数据全在 `data/` 目录里：想整机备份就 `tar` 整个目录，想清空就在网页上"清空全部"（文件同时删除）。

## 4. 自测（不用硬件）

```bash
# 模拟设备一直在待机收听
KINECHO_URL=http://127.0.0.1:8000 python3 tools/sim_device.py listen

# 模拟孩子按了左键，上传一段合成语音（网页上立刻能看到）
KINECHO_URL=http://127.0.0.1:8000 python3 tools/sim_device.py say --seconds 2

# 看设备/消息状态
KINECHO_URL=http://127.0.0.1:8000 python3 tools/sim_device.py status
```

网页上按住说话 → `sim_device.py listen` 会打印"收到 #N … 回报已播"，
说明 `网页 → 服务端 → 设备` 这条链路通了。

跑单元测试：

```bash
uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt httpx pytest
.venv/bin/python -m pytest tests -q
```

## 5. 接口一览

详细约定见 [`../docs/protocol.md`](../docs/protocol.md)。鉴权支持三种写法：
`Authorization: Bearer <token>`、`X-KinEcho-Token: <token>`、`?token=<token>`（网页 `<audio>` 用最后一种）。

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/` | 手机网页 |
| GET | `/api/v1/health` | 存活检查（免鉴权） |
| POST | `/api/v1/messages?direction=up\|down` | 上传一条 WAV（`body` 就是文件内容） |
| GET | `/api/v1/messages` | 消息列表（网页） |
| GET | `/api/v1/messages/{id}/audio` | 取音频（支持 Range） |
| POST | `/api/v1/messages/{id}/played` | 标记已听/已播 |
| DELETE | `/api/v1/messages/{id}` | 删除一条 |
| DELETE | `/api/v1/messages?device=xxx` | 清空某设备全部消息 |
| GET | `/api/v1/device/{id}/inbox?wait=20&after=N` | 设备长轮询待播队列 |
| POST | `/api/v1/device/{id}/heartbeat` | 设备心跳（可选） |
| GET | `/api/v1/status` | 设备在线状态 + 待听条数 |

调试页面：`/api/docs`（FastAPI 自带 Swagger）。

## 6. 已知边界

- **单家庭单设备**：没有账号体系，一个口令全家通用；设备名允许字母数字下划线短横线。
- **不做音频转码**：只接受 16 kHz 单声道 16 bit WAV（设备端自己也是这个格式）。
  手机端用 Web Audio 直接编 WAV，所以不需要 ffmpeg。
- **上限**：单条 2 MB（约 65 秒），列表一次最多 500 条；够留言用，不做长录音。
- **公网暴露**：这是给局域网设计的，若要上公网请务必：改口令 + 上 HTTPS + 只暴露本服务端口。
