# 小伴音盒 App（React Native / Expo）

Android 客户端。**蓝牙只用来配置设备，语音留言全部走 Wi-Fi 上的 HTTP**。

```
┌────────────────────────────┐        蓝牙（只在配置模式）        ┌──────────────┐
│ 蓝牙配置页                  │ ────────────────────────────────▶ │ BK7258 设备  │
│  扫 KinEcho-XXX → 连上      │   Wi-Fi / 服务端地址 / 配对码       │  GATT 0xFE00 │
│  音量 / 灯亮度 / 日志等级    │   音量 / 灯亮度 / 日志等级 / 日志流  └──────┬───────┘
└────────────────────────────┘                                      │ Wi-Fi HTTP
┌────────────────────────────┐                                      │ （语音）
│ 留言页                      │ ──────── 会话 cookie ───────────────▶│ server/
│  按住说话（16 kHz WAV）      │ ◀────── 列表 / 音频 / 回执 ──────────┘
│  播放 / 删除                 │
└────────────────────────────┘
```

## 技术选型

| 件 | 选型 | 为什么 |
|---|---|---|
| 脚手架 | **Expo SDK 58**（RN 0.88）+ `expo-router` | 文件路由、构建链一条命令；BLE/录音都需要 dev client，Expo 的 prebuild 一样支持 |
| UI | **React Native Paper 5（Material 3 默认主题）** | 页面全用框架默认组件（Appbar/Card/List/TextInput/SegmentedButtons/Snackbar），不自己画设计 |
| 蓝牙 | `react-native-ble-plx` | 唯一活跃维护的 RN BLE 库，支持读写/通知/MTU |
| 录音 | `expo-audio` 的 `AudioStream` | 直接录 **16 kHz 单声道 16 bit WAV**，和设备/服务端格式一致，服务端不用转码 |
| 播放 | `expo-audio` + 本地缓存文件 | 先带 cookie 下载到 cache，再交给播放器，避免播放器不带 cookie |
| 口令 | `expo-secure-store` | 存 Android Keystore，不进 AsyncStorage |

## 跑起来

环境：**JDK 17**、Android SDK（platform 37 / build-tools 36 / NDK 27.1.12297006）。
`compileSdk 37`（Expo SDK 58 的 AAR 元数据下限）、**`targetSdk 36`（Android 16）**、`minSdk 24`。

```bash
cd app
npm install --legacy-peer-deps      # react/react-dom 的 peer 版本冲突，见下
npx expo prebuild -p android        # 生成 android/（不入库）
(cd android && ./gradlew assembleDebug)
# 或者一步到位装到手机：
npx expo run:android                # Expo Go 跑不了 BLE，必须 dev build
```

> `assembleRelease` / `./gradlew` 直接跑需要 SDK 路径。`expo run:android` 会自己带，
> 手敲 gradlew 时要显式给：`ANDROID_HOME=$HOME/Android/Sdk JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 ./gradlew assembleRelease`
> （JDK 21 只有 JRE 的话会报 `does not provide [JAVA_COMPILER]`，见下）。

### debug 包 vs release 包：别把「unable to load script」当代码 bug

| 变体 | JS bundle | 启动依赖 | 装到手机上会出现 |
|---|---|---|---|
| `assembleDebug` | **不内置**，运行时从 Metro 拉 | 必须 Metro 在跑 + 手机能连到 8081 | Metro 没起/连不上 → **`Unable to load script`** 红屏 |
| `assembleRelease` | 内置 `assets/index.android.bundle`（Hermes 字节码） | 无 | 断网断 USB 都能启动 |

所以给真机装包（给家里人用的那台）**一定用 release**：

```bash
(cd android && ./gradlew assembleRelease)
adb install -r android/app/build/outputs/apk/release/app-release.apk
```

release 变体在 `app/build.gradle` 里沿用 `signingConfigs.debug`（Expo 模板默认），
自用够了；要上架再换自己的 keystore。`gradle.properties` 里 `enableMinifyInReleaseBuilds=true`，
R8 会裁掉没引用的代码，改完原生依赖记得跑一遍真机冒烟。

确实要调试 debug 包时，把 Metro 和端口转发一起起来：

```bash
npx expo start --dev-client          # 终端 A：Metro 在 :8081
adb reverse tcp:8081 tcp:8081        # 手机 -> 电脑（换 USB 口/重插都要重做）
adb shell am force-stop com.kinecho.app && adb shell am start -n com.kinecho.app/.MainActivity
```

> debug 下还会弹 LogBox 警告。**那条黄色横幅会盖住底部 tab 栏**，出现警告时
> 「切 tab 点不动」往往是横幅吃掉了点击，不是导航坏了。

### 国内网络：Gradle / Maven 走镜像

`expo prebuild` 每次都会重新生成 `android/`，手改 `gradle-wrapper.properties` 会被冲掉，
所以镜像由 **config plugin** 注入（`plugins/withChinaMirrors.js`，已挂进 `app.json`）：

- Gradle 发行包 → `mirrors.cloud.tencent.com/gradle`（同版本同文件名）
- Maven 依赖 → `maven.aliyun.com`（public / google / gradle-plugin），
  同时插到 `buildscript.repositories`、`allprojects.repositories`、`settings.gradle` 的 `pluginManagement`

想验证"官方源也能装"，或者跑 CI（GitHub runner 直连官方更稳）：

```bash
KINECHO_CN_MIRROR=0 npx expo prebuild -p android --clean
```

> 顺带记两个本地踩坑：`/usr/lib/jvm/java-21-openjdk-amd64` 只有 JRE（没有 javac）时
> Gradle 会报 `Toolchain installation ... does not provide [JAVA_COMPILER]`，装 `openjdk-21-jdk`
> 或用 JDK 17 的 `JAVA_HOME` 即可；NDK 目录里只有 `.installer` 没有 `source.properties`
> 也是同一个症状（`[CXX1101] NDK ... did not have a source.properties file`），`sdkmanager "ndk;27.1.12297006"` 重装。

> `--legacy-peer-deps`：`expo-router` 的 web 依赖链会拉 `react-dom@19.3.1`，
> 它要求 `react@^19.3.1`，而 Expo SDK 58 锁的是 `react@19.3.0`。只做 Android 时可以忽略这个冲突；
> 真要在 CI 里干净安装，就把这两行写进 `.npmrc`。

其它命令：

```bash
npx tsc --noEmit                    # 类型检查（CI 跑这个 + expo export）
npx expo export --platform android  # 只打 JS bundle，不需要真机
```

## 页面

| 页面 | 文件 | 内容 |
|---|---|---|
| 留言 | `app/(tabs)/index.tsx` | 按住说话（松手即上传）、列表、播放、删除 |
| 蓝牙配置 | `app/(tabs)/device.tsx` | 扫描 `KinEcho-XXX`、连接、Wi-Fi/服务端/配对码、音量/灯亮度滑杆、日志等级、实时日志、恢复出厂 |
| 设置 | `app/(tabs)/settings.tsx` | 服务端地址 + 管理员口令登录、生成配对码、已配对设备 |

## 协议

蓝牙部分和固件严格一一对应，常量在 `src/ble/protocol.ts`，
设计说明见 [`../docs/protocol.md`](../docs/protocol.md) §4.4。
`python3 ../tools/checks/check_ble_protocol.py` 会校验两边是否还一致（CI 也跑）。

服务端接口封装在 `src/api/client.ts`，认证沿用“管理员口令换会话 cookie”。
