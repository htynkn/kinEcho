# KinEcho 功能设计与设备/服务端协议

> 这一版（2026-11）实现的是最核心的闭环：**按住说 → 上传 → 手机听 / 手机说 → 设备亮灯 → 拍一下听**。
> 全部代码：设备端 `firmware/kinecho_check/ap/`，服务端 `server/`，协议本文。

---

## 1. 设计约束（决定了下面所有取舍）

| 约束 | 后果 |
|---|---|
| 设备无屏、只有 2 个键 + 1 颗 WS2812B | 交互只有"按住说/拍下听"，所有反馈靠灯颜色+节奏+提示音 |
| 只有 1 颗灯，红/绿/琥珀 | 每种状态必须用不同的**颜色×节奏**组合，不能只靠颜色 |
| BK7258 是双核 SMP（AP 跑应用 + lwip，CP 跑 Wi-Fi/BT 控制器） | 网络、音频都在 AP 侧写；DHCP 实际在 CP 完成，AP 拿到 IP 后按静态 IP 配置网卡 |
| 断网也要能用 | 录音先落 PSRAM 再上传；上传失败只提示，不丢录音（见 §6.3） |
| 语音只走自己家的服务器 | 无第三方 SDK；局域网直连 `http://<内网IP>/api/v1/...`，上公网走反代 TLS |
| 要能放到公网自建 VPS | 家长面用会话 cookie、设备面用可吊销的 per-device token；凭据不能进 URL（见 §3） |
| 单条留言 10~30 秒 | 32 kHz 采集、16 kHz 存储，20 秒缓冲 = 1.25 MB PSRAM |

**音频格式统一为：WAV / PCM / 16 kHz / 单声道 / 16 bit / 小端。**
设备端采集用 32 kHz（DMIC 数字麦在这个采样率下信噪比最好），编码时 2:1 抽取到 16 kHz 再上传；
手机端用 Web Audio 直接编 16 kHz WAV。两边格式一致，服务端**不做任何转码**，也不需要 ffmpeg。

---

## 2. 端到端时序

### 2.1 孩子说（上行）

```
孩子按住 KEY1
  ├─ 设备：红灯常亮；DMIC 32 kHz 采样进 PSRAM（最长 20 s）
孩子松手
  ├─ 设备：2:1 抽取到 16 kHz + 去直流 + 自适应增益（峰值约 70%）
  ├─ 设备：套 44 字节 WAV 头 → POST /api/v1/device/kinecho/messages
  ├─ 服务端：校验 RIFF/WAVE、解析时长 → 落盘 data/kinecho/<id>.wav + 入库 → 201
  └─ 设备：上传中不改灯 → 成功提示音（两声上行）→ 绿呼吸（如果还有没听的）
手机 App（React Native，切回前台自动刷新）
  └─ 列表出现"孩子 · 0:06 · 未听"，点 ▶ 播放，播完自动标"已听"
```

### 2.2 父母说（下行）

```
父母在 App 里按住"按住说话"（16 kHz WAV，最长 30 s）
  ├─ POST /api/v1/messages?direction=down
  └─ 服务端：入库，pending_to_device + 1
设备（长轮询 /device/kinecho/inbox?wait=20 正挂着）
  ├─ 服务端最多 250 ms 内返回新消息
  ├─ 设备：绿呼吸 + 新消息提示音
  ├─ 设备：立刻预取该条 WAV 到 PSRAM（打印"已下载 #N"）
孩子拍 KEY2
  ├─ 设备：绿灯常亮 → I2S 播放（去直流 + 增益到 85% 满量程）
  ├─ 播完 → POST /api/v1/device/kinecho/messages/<id>/played → 服务端标"已播"
  └─ 队列里还有就接着等下一次拍击
```

---

## 3. 接口约定

- 基址：`https://<域名>`（自建 VPS 走反代）或 `http://<内网IP>:8000`（纯局域网）
- **两个认证面，凭据互不通用**：

| 面 | 凭据 | 怎么带 |
|---|---|---|
| 家长（人） | 管理员口令换来的会话 cookie | 浏览器自动带 `kinecho_sess`，`HttpOnly; Secure; SameSite=Lax` |
| 设备（机器） | 配对码 claim 下发的 per-device token | `X-KinEcho-Token: <token>` 或 `Authorization: Bearer <token>` |

- URL 里**不再接受** `?token=`：凭据不能进访问日志、浏览器历史和 Referer
- 所有请求 `Connection: close`（设备端 HTTP 客户端刻意不做 keep-alive）
- 设备名（`device`）只允许 `[A-Za-z0-9_-]{1,64}`，默认 `kinecho`

### 3.0 配对（设备第一次上线）

```http
POST /api/v1/devices/pair_code          ← 家长面（cookie）
→ 200 {"ok":true,"code":"ABCD-EFGH","expires_at":1764312345678,"ttl_s":600}

POST /api/v1/devices/claim              ← 免认证，但是全链路唯一的写入口
Content-Type: application/json
{"code":"ABCD-EFGH","device":"kinecho","info":"客厅"}
→ 201 {"ok":true,"device":"kinecho","token":"<43 字符>","server_time":...}
```

- 配对码 8 位 Base32（去掉 0/O/1/I，40 bit）、10 分钟 TTL、**一次性**、大小写和连字符都不敏感
- 失败一律 `401 invalid_code`，不区分"不存在/过期/已用过"，避免变成探测接口
- 限速：单 IP 3 次/小时、全局 30 次/小时 → `429`
- 设备把 `token` 写进配置区（easyflash），之后所有请求都带它
- 同一个 `device` 重复 claim 会换新令牌（家长自己发起的重新配对）；App 里「移除设备」= 令牌置空，设备下次请求即 `401`

### 3.1 上传留言

**上行（孩子说的话）走设备面，路径里的设备名自带归属，不用再传 `device` 参数：**

```http
POST /api/v1/device/kinecho/messages
X-KinEcho-Token: <设备令牌>
Content-Type: audio/wav
Content-Length: 64044

<RIFF....WAVEfmt ...data ....>   ← 裸 WAV 字节
```

```json
{"ok":true,"message":{"id":12,"device":"kinecho","direction":"up","mime":"audio/wav",
 "size":32044,"duration_ms":1000,"sample_rate":16000,"channels":1,
 "created_at":1764312345678,"played_at":null,
 "audio_url":"/api/v1/device/kinecho/messages/12/audio"}}
```

**下行（父母说的话）只能走家长面**，App 会话不能扮成孩子：

```http
POST /api/v1/messages?direction=down      ← 会话 cookie
Content-Type: audio/wav
```

| direction | 谁发的 | 认证 | 谁会取走 |
|---|---|---|---|
| `up` | 设备（孩子） | 设备令牌 | 手机 App |
| `down` | 手机 App（父母） | 会话 cookie | 设备长轮询 |

错误：`400` 空请求体 / 设备名非法 / App 会话发 `direction=up`，`401` 令牌无效（已被吊销），
`403` 令牌与路径里的设备不匹配，`413` 超过 2 MB，`415` 不是合法 WAV。
**上传失败设备端只提示不重发**（录音仍在 PSRAM 里，可当场再按一次 KEY1 重录）。

### 3.2 设备长轮询

```http
GET /api/v1/device/kinecho/inbox?wait=20&after=11
X-KinEcho-Token: <设备令牌>
```

```json
{"ok":true,
 "messages":[{"id":12,"device":"kinecho","direction":"down","mime":"audio/wav",
              "size":32044,"duration_ms":1000,"sample_rate":16000,"channels":1,
              "created_at":1764312345678,"played_at":null,
              "audio_url":"/api/v1/device/kinecho/messages/12/audio"}],
 "cursor":12,"wait_ms":734,"server_time":1764312346123}
```

- `wait`：最多挂起秒数（服务端上限 30），没有新消息就返回空数组，设备立刻再发一次。
- `after`：设备已见过的最大 id，避免重复下发。
- `limit`：单次最多返回几条（默认 16，上限 32）。固件解析缓冲区只有 4 KB，所以自己传 `limit=8`。
- 服务端筛选条件：`direction='down' AND played_at IS NULL AND deleted_at IS NULL AND id > after`。
- **同一设备最多 2 个并发长轮询**，第 3 个直接 `429`：令牌被偷时不能靠开满天长轮询耗尽 worker。
- 设备每 40 ms 检查一次按键：**按住 KEY1 会主动中断长轮询**，所以"想说话时按一下就录"不会被 20 秒等待卡住。
- 预取：设备拿到新消息后立刻 `GET /api/v1/device/kinecho/messages/12/audio` 把 WAV 拉到 PSRAM，这样拍 KEY2 时几乎零延迟。

### 3.3 下载与回执

设备面（令牌）：

```http
GET  /api/v1/device/kinecho/messages/12/audio  → 200 audio/wav
POST /api/v1/device/kinecho/messages/12/played → 200 {"ok":true,...}（幂等）
GET  /api/v1/device/kinecho/latest             → 200 {"ok":true,"id":12}（没有则 id=0）
POST /api/v1/device/kinecho/heartbeat          → 200 {"ok":true,"status":{...}}
```

`/latest` 只算**下行**留言：孩子刚说完一句时，长按 KEY2 重播不应该把自己刚才的录音再放一遍。

家长面（会话 cookie）：

```http
GET    /api/v1/messages/12/audio    → 200 audio/wav（支持 Range，<audio> 直接播，URL 里不带令牌）
POST   /api/v1/messages/12/played   → 200 {"ok":true,...}，服务端写 played_at
DELETE /api/v1/messages/12          → 200 {"ok":true,"id":12}（软删除 + 删文件）
DELETE /api/v1/messages?device=kinecho → 一键清空
GET    /api/v1/status               → 设备在线（90 s 内有轮询）、待播/待听条数、占用字节
POST   /api/v1/devices/pair_code    → 一次性配对码
GET    /api/v1/devices              → 设备列表 + 在线状态
DELETE /api/v1/devices/kinecho      → 吊销设备令牌（设备下次请求 401，不用重烧固件）
```

### 3.4 服务端数据模型

```sql
messages(id, device, direction, mime, size, duration_ms, sample_rate, channels,
         file, created_at, played_at, deleted_at)
devices(id, token_sha256, created_at, last_seen, last_poll, info)
pair_codes(code_hash, created_at, expires_at, used_at)
sessions(token_hash, created_at, expires_at)
```

- 设备令牌和会话令牌**都只存 sha256**，库被拖走不等于设备/账号被接管。
- 配对码存 sha256，一次性：`UPDATE ... WHERE used_at IS NULL AND expires_at > now` 原子消费。
- 时间戳统一 UTC 毫秒；删除是软删除（`deleted_at`）并同时删掉 WAV 文件。
- 另有留存策略：默认 7 天后**硬删除**（`KINECHO_RETENTION_DAYS`，`0` 关闭）。
- 音频文件路径 `data/<device>/<id>.wav`。

---

## 4. 交互设计（孩子这一端）

### 4.1 按键语义

| 动作 | 行为 |
|---|---|
| **KEY1 按住** | 立刻开始录音，红灯常亮；最长 20 s，到点自动停；松手立即停止 |
| **KEY1 短于 0.4 s** | 当误触丢弃（闪一下绿灯），不上传 |
| **KEY2 拍一下** | 播下一条没听过的留言；播完自动回执 |
| **播放中拍 KEY2** | 立刻切下一条（当前这条算听过） |
| **播放中按住 KEY1** | 立刻停并开始录音（当前这条**不**算听过，下次还会播） |
| **没有新留言时拍 KEY2** | 重听最近一条（本地记住的那条） |
| **KEY2 长按 ≥0.8 s** | 无条件重播**服务端最新一条**（不管之前听过没有；重启后也能用，开机时会先问一次最新 id） |
| **有网络操作时按住 KEY1** | 中断当前请求，优先录音 |
| **两键同时按住 ≥ 5 s** | 进蓝牙配置模式（BLE 从机，广播名 `KinEcho-XXX`）；录音中也能触发，会放弃这段录音 |
| **蓝牙配置中按任意键** | 退出蓝牙配置模式（进配置时正按着两个键，所以要先松开一次才认按键） |

### 4.2 单灯语义（颜色 × 节奏，严格互斥）

| 状态 | 颜色 | 节奏 | 说明 |
|---|---|---|---|
| 正在连 Wi-Fi / 重连 | 琥珀 | 慢闪 1 Hz（亮 300 ms） | 开机、掉线重连 |
| 待配对 / 蓝牙配置中 | 琥珀 | 三闪 / 2 s | 还没 claim，需要蓝牙配置；与“连 Wi-Fi”的慢闪区分 |
| 录音中 | 红 | 常亮 | 孩子最需要看到的"我在听你说" |
| 上传/下载中 | 不变 | — | 网络收发不占灯（否则手机一发消息灯就乱闪） |
| 有新留言没听 | 绿 | 呼吸 2.4 s | 待机时唯一的提示，柔和不打扰 |
| 播放中 | 绿 | 常亮 | |
| 出错（上传失败/服务端连不上） | 红 | 单闪 200 ms（连续失败才触发） | 只闪一下，不连续闪 |
| 空闲无新消息 | 灭 | — | 省电，也不干扰 |
| 操作反馈（太短/没消息） | 绿 | 单闪 150 ms | 配合提示音 |

提示音（`ke_audio_beep`）：开始录音=单短“滴”，新留言/发送成功/出错各有短音。

### 4.2.1 语音播报（不只是灯）

灯只能表达“在干什么”，表达不了“为什么”——第一次用的时候"黄灯慢闪"和"黄灯三闪"
几乎没人分得出来。所以每个关键状态配一句人声（离线 TTS 生成、IMA ADPCM 压进 flash，
不联网也能说，解码见 `ap/ke_voice.c`，素材生成见 `firmware/tools/gen_voice.py`）：

| 时机 | 播报 |
|---|---|
| 开机有 Wi-Fi 配置 | 正在连接网络 |
| 连上 / 没连上 | 网络已连接 / 网络连不上，正在重试 |
| 两键 5 s 进蓝牙配置 | 进入蓝牙配置模式，请打开小伴音盒应用 |
| 配对成功（蓝牙配置或串口 claim） | 配对成功（蓝牙配置路径再补一句“请在滴声后说话”） |
| 开机还没配对 | 还没有配对，请同时按住两个按键五秒 |
| 收到新留言 | 你有一条新消息 |
| 开机就绪（已配对） | 按住左边按键说话，拍一下右边按键收听 |
| 上传成功 / 失败 | 消息已经发送 / 发送失败，请再说一次 |
| 录音时没网 | 网络还没连上，请稍后再试 |
| 按下 KEY1 | 单短“滴”（就是提示语里说的那个滴声） |

播报可被按键立刻打断（和长轮询/放音用同一套 abort 回调），不会卡住录音和蓝牙配置手势。

### 4.3 设备端状态机（单任务顺序执行）

```
            ┌──────────────────────────────────────────────┐
            │                 app_task 主循环               │
            │                                              │
  按键轮询 ─┤ 两键 5 s → 蓝牙配置（BLE 从机 + claim）      │
  (10 ms)   │ KEY2 → 取下一条(必要时下载) → 播放 → 回执      │
            │ KEY1 → 录音 → WAV 编码 → 上传 → 提示音        │
            │ 空闲 → 预取队列头 → 长轮询(20 s，可被 KEY1 打断) │
            └──────────────────────────────────────────────┘
```

刻意**只用两个常驻任务**：`app_task`（业务，顺序）+ `ke_led_task`（20 ms 画灯）；
蓝牙配置时额外起一个 `ke_logp` 任务把日志环形缓冲推给手机，退出配置就停喂。
BLE 协议栈回调只做"拷贝 + 置标志"，改配置/连 Wi-Fi/claim 仍然在 `app_task` 里顺序执行。
所有可能长时间阻塞的动作（`recv` 40 ms 切片、I2S 逐样点写）都带 abort 回调，
所以不需要队列/锁/信号量，也不会因为阻塞而错过按键。

### 4.4 蓝牙配置（无屏设备的“设置界面”）

> **BLE 只传配置，不传语音。** 留言的录音、上传、长轮询、下载、回执全部走 Wi-Fi
> 上的 HTTP（§2、§3）；蓝牙仅在“两键 5 秒”后的配置模式里出现，配完就停广播。
> 语音走 Wi-Fi 是因为 20 秒留言约 640 KB，BLE 传这个量级又慢又费电。

```
两键同时按住 ≥ 5 s
  → LED 琥珀三闪 + 两声提示音，起 BLE 从机（广播名 KinEcho-XXX，服务 0xFE00）
      XXX = WiFi STA MAC 最后三个字节的低 nibble（3 位十六进制，一台设备固定）
  → 手机 App 连上（手机不用离开原来的 Wi-Fi，也不影响设备连自家 Wi-Fi），
      读 INFO 看现状、订阅 LOG 看日志
  → App 依次写：SetWifi / SetServer / SetCode / SetVolume / SetLed / SetLog，最后 Apply
  → 设备：改配置 → 连 STA → POST /api/v1/devices/claim → 拿设备令牌
      ✓ 成功：存 easyflash，STATE 通知“完成”，5 s 后停广播
      ✗ 失败：**整体回滚**到进配置前的配置，RESULT 里写清原因
  → 5 分钟没配完 / 按任意键：停广播，按原配置回到正常模式
```

#### GATT 表

| 特征 | UUID | 权限 | 长度 | 用途 |
|---|---|---|---|---|
| 服务 | `0xFE00` | — | — | KinEcho 配置服务 |
| REQ | `0xFE01` | Write / WriteCmd | 128 | 手机 → 设备：命令帧，首字节是 op |
| STATE | `0xFE02` | Read + Notify | 2 | `[状态, 错误码]`，状态变化时主动通知 |
| INFO | `0xFE03` | Read | 196 | JSON：广播名/设备名/Wi-Fi/服务端/是否已配对/音量/灯/日志等级/MTU |
| RESULT | `0xFE04` | Read | 128 | 上一次操作的中文结果（App 收到 STATE 后读它） |
| LOG | `0xFE05` | Notify | 240 | 日志流：首字节 `0x01`，后面是 UTF-8 文本分片 |

广播数据：`flags + complete local name (KinEcho-XXX) + complete 16-bit service UUID (0xFE00)`。
App 按服务 UUID 过滤，用名字区分多台设备。

#### 命令帧（写 `0xFE01`）

| op | 名称 | 载荷 | 说明 |
|---|---|---|---|
| `0x01` | SetWifi | `ssid_len(1) ssid pass_len(1) pass` | 只放暂存区，Apply 才落盘 |
| `0x02` | SetServer | `http(s)://host[:port]` 文本 | 解析失败立刻回 `STATE=ERROR` |
| `0x03` | SetCode | 一次性配对码文本 | `ABCD-EFGH` |
| `0x04` | SetVolume | `0-100` | 立即生效并保存 |
| `0x05` | SetLed | `0-100` | 立即生效并保存 |
| `0x06` | Apply | 无 | 连 Wi-Fi → claim → 保存，过程用 STATE 通知 |
| `0x07` | Get | 无 | 立刻回一帧 STATE + 刷新 RESULT |
| `0x08` | Reboot | 无 | 重启设备 |
| `0x09` | Clear | 无 | 清空配置（含令牌），回到未配对 |
| `0x0A` | SetLog | `0..4` | 日志等级：关/错误/警告/信息/调试，存 easyflash `kelog` |

STATE 的状态：`0` 空闲、`1` 连 Wi-Fi、`2` Wi-Fi 已连、`3` 正在配对、`4` 完成、`5` 错误、`6` 已清空。
错误码：`1` 参数不合法、`2` Wi-Fi 连不上、`3` 配对失败、`4` 写 flash 失败、`5` 协议栈异常、`6` 没带配对码。

#### 日志流（`0xFE05`）

`KE_LOG()` 现在同时写串口和 2 KB 环形缓冲，蓝牙配置模式下由 `ke_logp` 任务把缓冲按
`MTU-3` 切片发出去（满了丢最旧的，绝不阻塞业务）。日志等级在 App 里一键切换，
串口和蓝牙同时生效——这解决了"设备没屏幕、配不上网时原因只在串口里"的问题。

#### 几个刻意的取舍

| 取舍 | 原因 |
|---|---|
| BLE 不做配对/加密 | 只在配置模式（5 分钟）广播；真要让设备指向别的服务器，还得能登录服务端拿到配对码 |
| 一次只处理一条命令 | 回调跑在协议栈任务里，只做拷贝；业务在 `app_task` 里顺序执行，不引入锁 |
| 日志可能从一行中间切开 | 少一次拼包逻辑，App 直接按字符流追加；日志不是协议数据 |
| 私有 CA 不走 BLE | 3 KB PEM 要自己做分片重组；用串口 `kinecho ca` 或 `ke_local.h` 更省事 |
| 音量/灯亮度存设备本地 | 不经过服务端，换手机也不丢，也不扩大隐私面；App 重连时从 INFO 读回来 |
| Wi-Fi + BLE 同时开要打 SDK 补丁 | AP 侧 `bluetooth.c` 还在用被 `#if 0` 关掉的老 RF API；见 §5 |

---

## 5. 固件实现要点（踩坑记录）

| 主题 | 结论 | 代码 |
|---|---|---|
| WS2812B 驱动 | SDK 没有，自己用 DWT 周期计数器做纳秒延时 + 直接操作 `GPIO_CFG` bit1；24 bit 期间关中断；开机先验证 DWT 真的在计数，不计数就退回忙等 | `ke_led.c` |
| DMIC 出数据 | 必须把 `AUD_CONFIG.bit3 (adc_en)` 置 1（与 ADC 共用 CIC 抽取链），否则 FIFO 永远空 | `ke_audio.c` `ke_audio_init()` |
| 采样方式 | 不轮询"有没有数据"，而是看 `AUD_FIFO_ST.bit23 (DMIC_EMPTY)`，非空读一个 `AUD_DMIC_PORT` 低 16 位 | `ke_audio_record()` |
| I2S 播放 | `I2S_GPIO_GROUP_1`（= P40/P41/P43，即原理图 I2S1）；16 bit 样点写 `uint32` 低半字，左右声道各写一次 | `ke_audio.c` `i2s_put()` |
| 音量 | 录音编码时自适应增益到 70% 峰值，播放时再拉到 85%，小声说话也听得清 | `ke_audio_encode_wav()` / `ke_audio_play_wav()` |
| 缓冲 | 全部用 `psram_malloc`：录音 1.25 MB + WAV 0.64 MB + 下载 2 MB | `ap_main.c` |
| Wi-Fi | `bk_wifi_sta_set_config()` + `bk_wifi_sta_start()`，之后轮询 `bk_wifi_sta_get_link_status()` == `WIFI_LINKSTATE_STA_GOT_IP` | `ke_net.c` |
| Wi-Fi 与蓝牙 | 本 SDK 的 `CONFIG_WIFI_ENABLE=1` 会让 `bk_bluetooth/soc/bk7236/bluetooth.c` 引用被 `#if 0` 掉的符号，编不过；本项目用不到蓝牙，配置里把 `BLUETOOTH_AP/BLUETOOTH_HOST_ONLY/BLE` 全关 | `ap/config/bk7258_ap/config` |
| AP 侧 lwip 缺符号 | `wifi_netif_notify_sta_disconnect` 等只有 CP 侧实现，AP 侧 lwip 却引用 → 补空实现 | `ke_wifi_shim.c` |
| Wi-Fi + BLE 共存 | CP 侧本来就是 `CONFIG_BLUETOOTH=y` + `CONFIG_BLE=y` + `CONFIG_WIFI_ENABLE=y`；AP 侧只要开 `BLUETOOTH_AP/HOST_ONLY/BLE/SUPPORT_IPC`。AP 的 `soc/bk7236/bluetooth.c` 仍引用 `#if 0` 掉的 `rf_pll_ctrl` / `CMD_RF_WIFIPLL_HOLD_BIT_SET`，以及 CP-only 的 `evm_stop_bypass_mac` / `rs_deinit`——AP 只是 HCI over IPC 的 host，RF 仲裁在 CP，所以这三处改 no-op，由 `tools/sdk_patch.py` 幂等打补丁 | `tools/sdk_patch.py` |
| HTTP 客户端 | 不用 SDK 的 httpc，自己写 ~250 行 socket 实现：响应头逐字节读、支持 Content-Length / chunked、`SO_RCVTIMEO=40 ms` 切片以便按键打断 | `ke_net.c` |

---

## 6. 可靠性设计

### 6.1 时延预算

| 环节 | 目标 | 实际预期 |
|---|---|---|
| 按住 KEY1 → 开始录音 | < 100 ms | 约 70 ms（长轮询最多阻塞 40 ms + 30 ms 消抖） |
| 松手 → 服务端入库 | ≤ 2 s | 20 s 录音约 640 KB，局域网 ≈ 0.5 s |
| 父母在 App 里说 → 设备亮绿灯 | ≤ 1 s | 长轮询 250 ms 轮询粒度 |
| 拍 KEY2 → 出声 | < 300 ms | 预取命中时只有 I2S 启动 + 功放上电 30 ms |

### 6.2 断线/出错

- Wi-Fi 掉线：主循环发现 `!ke_net_wifi_online()` → 琥珀慢闪 + 重新 `bk_wifi_sta_connect()`。
- 请求失败：红灯双闪 + 低音提示，1.5 s 后自愈；连续失败会 `bk_wifi_sta_disconnect()` 再连。
- 消息不丢：设备只有在**播放完成**后才 `POST /played`；没播过的消息在服务端始终是 `played_at = NULL`，
  设备重启（`after=0`）会重新拿到。播放被 KEY1 打断的那条也不会被标记。

### 6.3 已知取舍

| 取舍 | 原因 | 以后可以怎么做 |
|---|---|---|
| 上传失败不重试 | 20 s 语音不落 flash，重试逻辑会在弱网下反复烧 PSRAM 带宽 | 用 16 MB PSRAM 做 3 条离线队列 |
| 本地队列最多 8 条 | RAM 里只存元数据，音频串行预取 | 队列落 PSRAM 或 flash |
| KEY2 默认顺序播 | 与"孩子无屏幕"一致 | 已加：长按 KEY2 重播最新一条 |
| 没有电池电量提示 | 需要先标定 BAT_ADC 分压 | `P25/ADC1` 已有硬件，加 3.3 V 低电阈值即可接进灯效表 |
| DMIC 开机后常开（FIFO 持续采样） | 换来电"按键即录"的最小延迟，且避开了反复 init/stop 的未知风险 | 实测待机电流后，可改成录音前 `bk_aud_dmic_start()`、录完 `stop()`（探针里没验证过重复 init，需上板确认） |
| App 进入前台时拉一次 | 不引 WebSocket，服务端保持极小 | 需要实时推送时再上 SSE |
| 传输层默认明文，https 要配 | 局域网直连阶段先跑通闭环 | 填 `https://…` + 根证书即可（见 §9） |
| 设备令牌是对称凭据 | 实现成本最低；设备只存 43 字符到 easyflash | 要抗 flash 被读时换 mTLS（服务端把设备证书 CN 映射成 device id，协议不用改） |

---

## 7. 文件地图

```
firmware/kinecho_check/ap/
├── kinecho_config.h   ← 构建配置（引脚/音频/超时）\+ 可选引入不入库的 ke_local.h
├── ke_local.h.example ← 私密配置模板（Wi-Fi/地址/令牌）；复制成 ke_local.h，后者在 .gitignore
├── ke_config.[ch]     ← 配置区：easyflash 存一份，带 magic/version/crc32，坏了回落默认值
├── ke_cli.[ch]        ← 串口命令 `kinecho show|host|wifi|device|tls|claim|volume|led|log|reset`
├── ke_setup.[ch]      ← 蓝牙配置模式：接收 App 命令 + 连 Wi-Fi + claim，失败整体回滚
├── ke_ble.[ch]        ← BLE 从机：GATT 服务 0xFE00、广播名 KinEcho-XXX、命令解析、日志推送
├── ke_log.[ch]        ← 日志：串口 + 蓝牙双出口、等级可调（App 可改）、2 KB 环形缓冲
├── ke_tls.[ch]        ← mbedtls 客户端：pin 根证书、TLS 1.2、WANT_READ 切片
├── ke_ca.c            ← 内置公网信任锚（Let's Encrypt ISRG Root X1 + X2）
├── ap_main.c          ← 按键/录音/上传/轮询/播放 的状态机（读这个就懂全流程）
├── ke_audio.[ch]      ← DMIC 录音、WAV 编解码、I2S 播放、提示音
├── ke_net.[ch]        ← Wi-Fi STA + 极简 HTTP 客户端（可中断，域名解析 + 兜底 IP）
├── ke_api.[ch]        ← 设备面接口（claim/上行/长轮询/下载/回执/latest）+ 极小 JSON
├── ke_led.[ch]        ← WS2812B 位翻转驱动 + 灯效
├── ke_keys.[ch]       ← 双键消抖 + 原始电平快读
└── ke_wifi_shim.c     ← 补 AP 侧 lwip 引用的两个 CP-only 符号

firmware/tools/
├── build.sh           ← 同步到 SDK 并编译（没有 ke_local.h 也能编）
├── sdk_patch.py       ← 给 SDK 打 AP 侧 BLE 补丁（幂等，build.sh 会调）
├── cmd.py             ← 往串口发 CLI 命令：配 Wi-Fi/地址/配对码
└── mon.py             ← 抓串口日志

server/
├── app.py              ← FastAPI：两个认证面 + 全部接口
├── auth.py             ← scrypt 口令派生 / 令牌 / 配对码 / 限速（只用标准库）
├── store.py            ← SQLite 表结构 + WAV 头解析
├── genpass.py          ← 生成管理员口令
└── tools/              ← sim_device.py（电脑模拟设备）、gen_cert.sh（HTTPS 证书）

app/                    ← React Native（Expo）客户端，只做 Android
├── app/(tabs)/index.tsx    ← 留言：按住说话（16 kHz WAV）、播放、删除
├── app/(tabs)/device.tsx   ← 蓝牙配置：扫描/连接/改 Wi-Fi/音量/灯亮度/日志
├── app/(tabs)/settings.tsx ← 登录、生成配对码、设备列表
└── src/ble/                ← BLE 协议常量 + 客户端（react-native-ble-plx）
```

## 8. 烧板联调顺序

> 阶段说明：服务端是**两个认证面**（家长会话 cookie / 设备 per-device token），
> 固件侧 `ke_net.c` + `ke_api.c` 已对齐新协议（`/api/v1/device/<dev>/*` + claim 令牌 + TLS）。
> 前 3 步不需要硬件，第 4 步开始上板。

1. 起服务：`cd server && ./run.sh`（首次会自动生成管理员口令写入 `server/.env.local`，已 gitignore）；
   App 里填地址和口令登录，确认能录能放。
2. 配一台模拟设备：`tools/sim_device.py pair-code` 拿码 → `claim --code ...` → `listen`，
   App 说一句 → 终端应打印"收到 #N … 回报已播"。
3. 验证吊销：App 的「移除设备」或 `tools/sim_device.py revoke` → `listen` 应立刻 401。
4. `firmware/tools/build.sh flash`。没配 Wi-Fi/地址也能编译，设备会进"待配对"状态（琥珀三闪）。
5. 蓝牙配置（二选一）：
   - **App**：同时按住两个键 5 秒 → App「蓝牙配置」页扫到 `KinEcho-XXX` → 连上后填
     Wi-Fi、服务端地址、配对码 → 「应用配置」→ 页面上能实时看到设备日志和结果
   - **串口**（串口上先发 `ap_cmd`，`tools/cmd.py` 会自动补）：
     ```bash
     python3 firmware/tools/cmd.py "kinecho wifi <ssid> <pass>"
     python3 firmware/tools/cmd.py "kinecho host <域名或内网IP> <端口>"
     python3 firmware/tools/cmd.py "kinecho claim ABCD-EFGH" --wait 10
     python3 firmware/tools/cmd.py "kinecho cfgdump"      # 配不上时看 flash 实际存了什么
     ```
6. 串口看日志：应出现 `已联网，IP=… 服务端=…`、`配对完成：设备 kinecho 已就绪`、`就绪：按住 KEY1 …`。
7. 按住 KEY1 说一句 → App 应出现"孩子"的留言（灯：录音时红常亮，松手后恢复待机灯效 → 提示音）。
8. App 按住说话 → 设备绿灯呼吸 + 提示音 → 拍 KEY2 播放。

---

## 9. TLS（设备 → 服务端）

实现：`ap/ke_tls.c`，直接用 mbedtls。**不用** SDK 的 `bk_https` 封装，是因为那层在"这一拍没数据"
时会打一条 `BK_LOGE`，而长轮询每 40 ms 醒一次看按键，一次 20 秒轮询会刷屏几百行错误日志。

### 9.1 信任锚：pin CA，两种模式互斥

| 模式 | 信任锚 | 什么时候用 |
|---|---|---|
| 公网 CA（默认） | 内置 ISRG Root X1 + X2（`ap/ke_ca.c`，指纹与系统 ca-certificates 包一致） | 有域名，反代自动签 Let's Encrypt |
| 私有 CA | 串口 `kinecho ca <PEM>` 或 `ke_local.h` 的 `KE_TLS_CA_PEM`（easyflash key `keca`，≤3 KB）；蓝牙配置不带证书上传 | 自建 VPS 用 Caddy `tls internal`，或纯局域网 |

**互斥是有意的**：一旦上传了私有根，就**不再**信任公网根。否则攻击者拿一张任意公网证书
就能把"只用私有 CA"的部署降级成"任意 CA 签发的证书都认"。

### 9.2 协议栈约束（来自 SDK 的 mbedtls 配置）

- **TLS 1.2**：`projects/app/ap/config/bk7258_ap/mbedtls_custom_config_file.h` 只开了 1.2
- 密钥交换 ECDHE-RSA / ECDHE-ECDSA；对称 AES-GCM（**硬件加速** `MBEDTLS_GCM_ALT`）
- 用本地 uvicorn + 自签证书实测协商到 `ECDHE-RSA-AES256-GCM-SHA384`，TLS 1.0 被拒

### 9.3 已知取舍

| 取舍 | 原因 | 影响 |
|---|---|---|
| **不校验证书有效期** | 设备没有 RTC，SDK 的 mbedtls 也没开 `MBEDTLS_HAVE_TIME` | 安全性完全靠"链能落到 pin 的根"；对私有 CA 合适，对公网 CA 意味着过期证书仍可用 |
| 填 IP 时不发 SNI、不做域名匹配 | 局域网自建 CA 没法给 IP 签域名证书 | 此时只能靠 pinning；填域名（推荐）则正常校验证书域名 |
| 每个请求一次握手（不复用会话） | 沿用了 `Connection: close` 的老设计 | ECDHE-P256 是纯软件算，握手是主要开销；公网部署建议把 inbox 的 `wait` 调到 20~30 s |
| 只认单张 PEM | easyflash 单条记录容量有限 | 不支持 certificates bundle（公网根只内置了 LE 两张） |

### 9.4 自建 CA 的部署步骤

```bash
# 1) 服务器：Caddy 用 internal CA（没有域名 / 不想依赖 ACME 时）
#    Caddyfile 里写：tls internal

# 2) 导出 Caddy 的根证书（容器内是 /data/caddy/pki/authorities/local/root.crt）

# 3) 设备：串口 ap_cmd kinecho ca <PEM 内容>，或贴进 ke_local.h 的 KE_TLS_CA_PEM
#    （蓝牙配置页不传证书：3 KB 的 PEM 走 BLE 要自己做分片重组，不值）

# 4) 服务端地址填 https://kinecho.example.com
```
