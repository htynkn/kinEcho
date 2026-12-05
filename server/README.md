# KinEcho 服务端

家庭局域网或自建 VPS 上跑的一个小服务：**设备（孩子）按住说话 → 上传到这里；手机 App 听；家长在 App 里说话 → 设备来取**。
只有 FastAPI + SQLite，没有外部依赖、没有云服务、**没有前端页面**——界面全在 `app/` 那个 React Native 应用里。
设备的语音通道只有 Wi-Fi（HTTP）；蓝牙只在配置模式里用来下发 Wi-Fi/地址/配对码/音量/灯亮度。

```
┌──────────────┐  设备面：per-device token          ┌────────────────────────┐
│  BK7258 设备  │ ─────────────────────────────────▶ │  server/              │
│  KEY1 录音    │ ◀───────────────────────────────── │  SQLite + data/*.wav   │
└──────────────┘        待播留言 + WAV              └───────────┬────────────┘
                                                                │ 家长面：会话 cookie
                                                     ┌──────────▼────────────┐
                                                     │ 小伴音盒 App（Android）│
                                                     │ 按住说话 / 播放 / 删除 │
                                                     │ 蓝牙配置 / 生成配对码  │
                                                     └───────────────────────┘
```

## 1. 快速开始

```bash
cd server
./run.sh --tls        # 首次启动会自动生成管理员口令，写进 server/.env.local
```

- 口令文件 `server/.env.local`（权限 600，**已在 `.gitignore` 里**）：本地调试再也不用每次 export；
  想换口令就改这个文件，想用环境变量就 `KINECHO_ADMIN_PASSWORD='...' ./run.sh --tls` 盖掉它
- 服务端**没有任何默认口令**：随机生成的不算共享秘密，不会退化成“全网都一样的出厂口令”
- 生产环境想强制“不给口令就不启动”：`KINECHO_NO_AUTOGEN=1 ./run.sh --tls`
- App：在「设置」页填 `https://<IP>:8443` + 管理员口令（登录状态保持 7 天）
- 建议走 HTTPS：设备侧只 pin 你自己的根证书（见 `docs/protocol.md` §9），
  `--tls` 会用 `tools/gen_cert.sh` 生成的证书

配设备：

1. App「设置」页 → 「生成配对码」→ 拿到一次性配对码（形如 `ABCD-EFGH`，10 分钟有效）
2. 把配对码交给设备，三种方式：
   - **蓝牙配置（推荐）**：设备上同时按住两个键 5 秒 → App「蓝牙配置」页扫到 `KinEcho-XXX` →
     连上后填 Wi-Fi、服务端地址、配对码 → 「应用配置」
   - **串口（开发期）**：`python3 tools/cmd.py "kinecho wifi …"` + `kinecho claim ABCD-EFGH`
   - **脚本**：`tools/sim_device.py claim --code ABCD-EFGH`
3. 设备换到自己的令牌存进 flash，之后所有请求都带这个令牌；同一个面板里可以随时「移除」设备

## 2. 认证模型（为什么不是一个口令）

**一个域名，两个互不相通的认证面：**

| | 家长面（人） | 设备面（机器） |
|---|---|---|
| 凭据 | 管理员口令 → `HttpOnly; Secure; SameSite=Lax` 会话 cookie | 配对码 claim 出来的 per-device token |
| 存储 | 会话存服务端（可一键踢下线），口令只留内存里的 scrypt 派生值 | 库里只存 `sha256(token)` |
| 失效方式 | 退出登录 / 过期 | App 里移除设备（或 `DELETE /api/v1/devices/{id}`），10 秒内 401，不用重烧固件 |
| 能做什么 | 听、说、删、配对、吊销设备 | 只发上行、取自己设备的下行、回报已播 |

不能共用一个口令的原因：设备口令只能编进固件，**泄露了没法吊销、没法重编单台**，而且拿到它就等于拿到全部权限（包括往孩子喇叭里发消息）。设备令牌是服务端发的一次性的、可按设备吊销的凭据，成本只有一张表和两个接口。

几条硬规矩：

- 口令用 **scrypt**（`n=2^15, r=8`，约 32 MB / 100 ms）派生，明文不落盘、不进日志、不进 URL
- `<audio>` 播放靠同源 cookie，**URL 里不带任何凭据**（以前 `?token=` 会掉进访问日志）
- 登录：单 IP 8 次 / 5 分钟；配对码：单 IP 3 次 / 小时、全局 30 次 / 小时
- 配对码 8 位 Base32（40 bit）、10 分钟 TTL、一次性；失败一律 401 不区分原因
- 设备令牌和路径上的设备名必须一致，跨设备读写一律 403/404
- 同一设备最多 2 个并发长轮询（防止令牌被偷后开满天占满 worker）

## 3. 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `KINECHO_ADMIN_PASSWORD` | 自动生成 | App 登录口令。优先用环境变量，其次 `server/.env.local`，都没有就随机生成一个写进 `.env.local` |
| `KINECHO_NO_AUTOGEN` | `0` | 设 `1` = 没口令就不启动（生产环境推荐） |
| `KINECHO_DATA_DIR` | `server/data` | SQLite + WAV 存放目录 |
| `KINECHO_DEVICE_ID` | `kinecho` | 默认设备名（claim 时没指定就用它） |
| `KINECHO_COOKIE_SECURE` | `1` | 本地 http 调试时设 `0`（`run.sh` 自动处理） |
| `KINECHO_SESSION_DAYS` | `7` | App 登录有效期 |
| `KINECHO_RETENTION_DAYS` | `7` | 留言自动删除天数，`0` 关掉 |
| `KINECHO_PAIR_TTL` | `600` | 配对码有效期（秒） |
| `KINECHO_SCRYPT_N` | `32768` | 口令派生强度，小 VPS 内存吃紧可降到 `16384` |
| `KINECHO_DEBUG` | 关 | `1` 打开 `/api/docs`（**公网上别开**） |

限速参数：`KINECHO_LOGIN_LIMIT` / `KINECHO_LOGIN_WINDOW`、`KINECHO_CLAIM_IP_LIMIT` /
`KINECHO_CLAIM_GLOBAL_LIMIT` / `KINECHO_CLAIM_WINDOW`。

## 4. 接口一览

详细约定见 [`../docs/protocol.md`](../docs/protocol.md)。

**家长面**（会话 cookie）：

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/v1/session` | 口令换 cookie |
| GET | `/api/v1/session` | 探活（不用 401 也能知道要不要弹登录框） |
| DELETE | `/api/v1/session` | 退出登录（服务端删会话） |
| POST | `/api/v1/devices/pair_code` | 生成一次性配对码 |
| GET | `/api/v1/devices` | 设备列表 + 在线状态 |
| DELETE | `/api/v1/devices/{device}` | 吊销设备令牌 |
| POST | `/api/v1/messages?direction=down` | 上传一条留言（家长端只能发下行） |
| GET | `/api/v1/messages` | 消息列表 |
| GET | `/api/v1/messages/{id}/audio` | 取音频（支持 Range，`<audio>` 直接播） |
| POST | `/api/v1/messages/{id}/played` | 标记已听 |
| DELETE | `/api/v1/messages/{id}` | 删除一条 |
| DELETE | `/api/v1/messages?device=xxx` | 清空该设备全部留言 |
| GET | `/api/v1/status` | 待播/待听条数、占用字节 |

**设备面**（`X-KinEcho-Token: <token>` 或 `Authorization: Bearer <token>`）：

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/v1/devices/claim` | 配对码换设备令牌（**唯一免认证的写接口**） |
| POST | `/api/v1/device/{device}/messages` | 孩子说的话（裸 WAV） |
| GET | `/api/v1/device/{device}/inbox?wait=&after=` | 长轮询待播队列 || GET | `/api/v1/device/{device}/messages/{id}/audio` | 取下行音频 |
| POST | `/api/v1/device/{device}/messages/{id}/played` | 播放完成回执（幂等） |
| POST | `/api/v1/device/{device}/heartbeat` | 心跳（可选） |
| GET | `/api/v1/device/{device}/latest` | 最新一条下行留言的 id（长按重播用） |

`GET /api/v1/health` 免认证，给反代和 uptime 检查用。

## 5. 自测（不用硬件）

```bash
export KINECHO_URL=http://127.0.0.1:8000
export KINECHO_ADMIN_PASSWORD='和 run.sh 用的一样'

python3 tools/sim_device.py pair-code                 # 生成配对码
python3 tools/sim_device.py claim --code ABCD-EFGH    # 换令牌（存到 ~/.cache/kinecho/）
python3 tools/sim_device.py listen                    # 假装设备在待机
python3 tools/sim_device.py say --seconds 2           # 假装孩子说了一句
python3 tools/sim_device.py status                    # 看设备状态
```

App 上按住说话（或者在电脑上用 curl 传一段 WAV）→ `listen` 会打印"收到 #N … 回报已播"，说明
`App → 服务端 → 设备` 这条链路通了。`revoke` 可以模拟 App 里的「移除设备」。

跑单元测试：

```bash
.venv/bin/python -m pytest tests -q
```

## 6. 目录与数据

```
server/
├── app.py           HTTP 接口 + 两个认证面
├── auth.py          scrypt / 令牌 / 配对码 / 限速（只用标准库）
├── store.py         SQLite 表结构 + WAV 头解析
├── genpass.py       生成管理员口令
├── tools/
│   ├── sim_device.py   在电脑上顶替设备跑协议
│   └── gen_cert.sh     生成局域网自签证书
├── tests/test_api.py   接口测试（pytest）
└── data/           运行后生成：kinecho.db + <device>/<id>.wav
```

数据全在 `data/` 目录里：整机备份就 `tar` 整个目录（**和 `.env.local` 里的口令一起备份**，否则重装机器会进不去）；
想清空就在 App 里「清空全部」，文件同时删除；另有 7 天自动留存策略。

## 7. 放到公网时

这个服务现在按「会暴露在公网」设计，但仍然建议套一层反向代理：

```caddyfile
kinecho.example.com {
    @device path /api/v1/device/* /api/v1/devices/claim /api/v1/health
    reverse_proxy @device 127.0.0.1:8000
    reverse_proxy 127.0.0.1:8000      # 以后要挂 forward_auth / basic_auth 就加这里

    flush_interval -1                  # 长轮询不能被缓冲
    transport http { read_timeout 60s }
}
```

- 只暴露反代的 443，应用端口 `127.0.0.1:8000` 不要 publish 到公网
- 按路径把设备面和家长面分开，是为了以后能单独给家长面加网络级身份门（Cloudflare Access / Tailscale / mTLS），**而不用拆域名**
- 如果哪天想上「设备 pin 自己的 CA」，设备信任锚在蓝牙配置阶段下发，服务端这边换成私有 CA 签的证书即可

## 8. 已知边界

- **单实例单家庭**：一个管理员口令、一个 `data/` 目录。要多人用请一个家庭跑一个实例
- **代码里没有账号体系**：不做注册、找回密码、多租户
- **不做音频转码**：只接受 16 kHz 单声道 16 bit WAV（设备端和 App 端自己就是这个格式，
  App 用 `expo-audio` 的 AudioStream 直接录成 16 kHz WAV）
- **限速是进程内的**：单进程 uvicorn 够用；以后开多 worker 要把限速挪到反代
- **设备密钥存在 flash**：拿到实物并把 flash 读出来的人可以冒充那台设备。防这个需要 OTP/eFuse 或 mTLS，属于后续加固
- **固件侧**：已迁移到设备面协议（claim + per-device token + easyflash 配置 + 串口/蓝牙配置两种方式），
  并支持 **https**：设备只 pin 你自己的根证书（或内置的 Let's Encrypt 根），
  证书有效期不校验（设备没 RTC），见 `docs/protocol.md` §9
