"""KinEcho 小伴音盒外壳 — build123d 参数化建模
===============================================
运行::

    uv run enclosure.py        # 建模 + 导出 STEP/STL + 尺寸/干涉/公差自检

外形 **99.8 × 45.2 × 44.7**（含顶盖面板凸边框 3 × 高度；底座顶面 42.9）：
X 压在 100 以内（嘉立创 3D 打印免费打样限 ≤100×100×100），X:Y = 2.2。
喇叭朝**前脸（-Y）**出声，因为它必须整颗置于板框之外，才能同时：

* X ≤ 100：板框 94.975 + 两端壁 → X 链已经到 99.775；18650 长 69，
  如果喇叭也沿 X 排在板下，需要 30+69+隔板 ≈ 105，超一线；
* 喇叭（含磁钢）远离 2 颗麦（+X 边）和天线净空段（模组 X 62–80）。

设计基准（全部来自 PCB 3D 模型的实测值，见 ``pcb_model.py``）：

* 板框 **94.975 × 39.975 × 1.586**，四角 R2.987，4 × Ø2.7 安装孔
* 2 个 MX 轴轴心 (24.765,16.891) / (44.577,16.891)，键体顶面 z=13.04
* 拨动开关在 +Y 边、USB-C 在 -X 边、2 个顶出声 PDM 麦 + 状态灯在 +X 边
* **两颗灯**：LED2 = SK6812RGBW（状态灯，5.0×4.9，**在两个大键中间**，外壳
  38.84/32.69）、LED1 = 红色 1206（充电灯，靠 +Y 边，外壳 13.72/40.23）
  —— 两颗都要开导光孔
* **两颗麦中间那颗 5.2×5.2 是轻触按键 SW2**（外壳 90.30/21.72），不是灯，
  外壳**不开孔**
* **板下插件（会占底部空间，所有板下特征都按 SOLDER_CLEAR=1.0 让开）**：
  2 个 PH2.0 接线座沉到板下 6.0（X 19.9–25.9/Y 34.9–39.5 与
  X 49.2–53.8/Y 0.05–6.05）；拨动开关本体 12.9×5.6 伸到板下 1.9；
  2 个 MX 键体 14×15.6 伸到板下 1.3；USB-C 壳体脚/焊包在 -X 端

三件式结构（外壳纯打印 + 一块亚克力面板）：

* **Base**（底座）= 底板 + 四壁 + **板下喇叭仓**（C49247001 /
  3020BOX-8Ω2W-2P1.25，本体 30×7.3×20，板下左前角，正面朝前脸，
  前壁开 7 条竖栅）+ **板下 18650 电池仓**（喇叭后面，长轴沿 X，焊线固定）
  + 4 个 Ø8 螺丝凸台 + 侧壁开口（USB-C / 拨柄 / 挂绳孔）
* **紧固**：M2.5 圆头螺丝从**底面**穿入（Ø6 沉孔 → 45° 导向锥 → Ø3.8 过孔
  → PCB → 顶盖立柱里的胶粘滚花螺母）。螺母腔 / 胶粘细节与 AgentDock
  完全一致（Ø3.8 腔 = 0.15/边胶层、Ø4.4×0.8 引导台阶兼储胶槽），**只是
  螺母不推到腔底、而是坐在柱脚上方 0.8**（靠重力定位，倒放点胶）——
  这样 M2.5×30 到 ×36 的螺丝都能用，不必卡死某一个长度
* **Lid**（顶盖）= 2.0 mm 顶板 + 一圈 **2.6 宽 × 1.8 高凸边框（亚克力窝，
  照 AgentDock）** + 3.0 mm 定位止口 + 4 根立柱（Ø6）+ 2 个 19×19 键窗
  （中间 0.81 窄条加厚成 5.0 高竖筋，另在顶板底下加 2 条 1.2×5.0 加强肋）+
  2 根 **麦克风导声管**（Ø4.4/Ø2.0）+
  2 个阶梯导光孔（状态灯 Ø6→Ø4.6→Ø3.4、充电灯 Ø4.2→Ø2.8）
* **Panel**（亚克力面板，嘉立创面板）= 1.5 mm + 0.16 背胶，嵌在凸边框
  内圈（单边 0.15），贴完比边框低 0.14；开孔：2 键窗 / 2 麦孔 /
  两个导光孔（SW2 处不开）。切割文件 `output/Panel.dxf`，下单参数见 `PANEL.md`。

打印方向：Base 底面贴床、Lid 顶面贴床，**两件都不需要支撑**（出音栅是竖直
通槽，桥接宽度只有 2.6）。
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path

from build123d import (
    Align, Box, Circle, Cone, Cylinder, ExportDXF, Pos, Rectangle,
    RectangleRounded, Rot, Unit, export_step, export_stl, extrude, import_step,
)

import pcb_model


def log(msg: str):
    """即时输出（CI 日志可能缓冲，必须 flush 才能实时看到进度）。"""
    print(msg, flush=True)


# ===========================================================================
# 1. 参数（单位 mm）
# ===========================================================================
# --- 壳体基本尺寸 ---------------------------------------------------------
WALL = 1.6                    # 前后壁厚（±Y）
WALL_X = 1.4                  # ±X 两端壁厚：只减两端。嘉立创 3D 打印免费
                              # 打样限 ≤100×100×100，板框 94.975 + 两端各
                              # (1.6+1.0) = 100.175 超了 0.175；把两端壁
                              # 减到 1.4（内腔 X 余量仍保留 1.0，螺丝对位
                              # 不受影响）→ 外形 99.775。1.4 = 3 道 0.4
                              # 挤出 + 0.2，强度和 1.6 没实质差别。
FLOOR = 1.6                   # 底板厚
CLEAR = 1.0                   # 内腔与 PCB 板边的单边间隙（照 AgentDock 的
                              # 第二版结论：±1.0 的活动量 + 加大的沉孔才拧得上）

# --- 板下喇叭仓（喇叭朝前 -Y 出声，在板下左前角）-------------------------
# PCB 上只有喇叭接线座（板下 PH2.0），喇叭本体由外壳定位。
# 选定 **C49247001 = XHXDZ 3020BOX-8Ω2W-2P1.25**（腔体喇叭，自带塑料后腔），
# 规格书（2025-06-18 版，Unit:mm ±0.3）：
#   * 本体 20.0±0.2 × 30.0±0.2 × 7.3±0.2（含正面 0.5 凸沿）
#   * 8Ω ±20%，额定 2W / 最大 2.5W，Fo 1.5kHz ±20%，SPL 97±3dB @0.1W/0.1m
#   * 出线 160±10 mm，端子 2P 1.25 间距
# 摆放：**30 沿 X、7.3 沿 Y、20 沿 Z**，正面朝 -Y 贴前壁出声。
# 为什么不像更早的版本那样竖在前脸的中层：
#   * 喇叭只在板下占 7.3 的 Y，整机 Y 能压到 45.2（而不是 64）；
#   * 喇叭到 X 13–43，离 2 个麦（+X 边 X ≥ 92）和天线净空段（模组
#     X 62–80）都足够远，不会啸叫/挡天线；
#   * -X 端两颗 Ø8 螺丝柱（X ≤ 9.4）自然让开，不用切沉孔。
# 3020BOX 自带密封后腔，外壳这边**不需要**再围封闭背腔，只有正面靠 1 mm
# EVA 泡棉跟前壁压紧；背面贴一块泡棉顶到板底，把喇叭往前顶。
SPK_TX, SPK_TY, SPK_TZ = 30.0, 7.3, 20.0   # 本体 X / Y / Z 尺寸
SPK_X0 = 13.0                 # 喇叭 -X 面：-X 螺丝柱 Ø8 边缘在 9.41，再让
                              # 1.3 给定位筋（2.0 厚）+ 0.3 间隙 → 13.0
SPK_GAP = 0.3                 # 喇叭与定位筋的单边间隙
CRADLE_T = 2.0                # 喇叭定位筋厚
CRADLE_H = 23.1               # 定位筋高：喇叭顶 21.6 + 1.5 挡边
SPK_FOAM = 1.0                # 喇叭正面与前壁之间 EVA 泡棉垫（压紧后约 0.7）
# 前壁出音栅（竖槽，FDM 不需要支撑）：全部落在喇叭 30×20 正面内
GR_N, GR_W, GR_PITCH, GR_H = 7, 2.6, 3.8, 16.5

# --- Z 向尺寸链 -----------------------------------------------------------
# 板下 25.8 = 电池 Ø19（+0.2 泡棉 → 顶面 20.8）+ 板下插件让位。
# 板下最低的插件是 2 个 PH2.0 接线座（沉到板下 6.0 → 21.4），电池顶面
# 20.8 与它还有 0.6 的余量（接线座在 Y 的两端，电池走中间，本来也不重叠）。
Z_UNDER = 25.8                # 板下净高：底板顶面 → PCB 底面
Z_PCB_BOT = FLOOR + Z_UNDER   # PCB 底面高度 = 27.40（凸台/仓壁/筋顶面）
Z_KEYS_CLEAR = 0.46           # 键体顶面与顶盖底面的间隙（照 AgentDock）
Z_LID_BOT = Z_PCB_BOT + 13.5  # 顶盖底面 = 底座壁顶 = 40.90
LID_T = 2.0                   # 顶板厚
Z_TOP = Z_LID_BOT + LID_T     # 顶板上表面 = 42.90

# --- 18650 电池仓（板下，喇叭后面，长轴沿 X）-----------------------------
# -Y 侧是喇叭仓的后筋（矮 14，键体下面）+ 仓 -Y 壁；+Y 侧壁、两端壁顶到
# Z_PCB_BOT，兼 PCB 中部支撑。
BATT_D = 19.0                 # 电池最大外径（Ø18.4 裸芯 + 热缩/保护板）
BATT_L = 69.0                 # 电池最大长度（65 裸芯 + 保护板 + 焊线）
BATT_PAD = 1.0                # 电池两端余量
BAY_WALL = 2.0                # 仓壁厚
BAY_LOW_H = 14.0              # 键体下面只能做矮的墙高
BAY_TALL_FROM_X = 55.5        # 从这里起没有键体了，-Y 侧墙可以拉满到板底
BATT_Z0 = 1.8                 # 电池最低点（底板 1.6 + 0.2 泡棉胶）

# --- Z 向尺寸链 -----------------------------------------------------------
# 板下 25.8 = 电池 Ø19（+0.2 泡棉 → 顶面 20.8）+ 板下插件让位。
# 板下最低的插件是 2 个 PH2.0 接线座（沉到板下 6.0 → 21.4），电池顶面
# 20.8 与它还有 0.6 的余量（接线座在 Y 的两端，电池走中间，本来也不重叠）。
Z_UNDER = 25.8                # 板下净高：底板顶面 → PCB 底面
Z_PCB_BOT = FLOOR + Z_UNDER   # PCB 底面高度 = 27.40（凸台/仓壁/筋顶面）
Z_KEYS_CLEAR = 0.46           # 键体顶面与顶盖底面的间隙（照 AgentDock）
Z_LID_BOT = Z_PCB_BOT + 13.5  # 顶盖底面 = 底座壁顶 = 40.90
LID_T = 2.0                   # 顶板厚
Z_TOP = Z_LID_BOT + LID_T     # 顶板上表面 = 42.90

# --- 紧固系统：与 AgentDock 完全一致的做法 --------------------------------
# M2.5 圆头螺丝从**底面**穿入：Ø6.0 沉孔（2.2 深）→ 45° 导向锥 → Ø3.8 过孔
# → PCB Ø2.7 孔 → 顶盖立柱里胶粘的 Ø3.5 滚花螺母（通孔螺纹）。
# 螺母腔 / 胶粘细节照搬 AgentDock：腔 Ø3.8（对 Ø3.5 螺母留 0.15/边胶层）、
# 柱脚处 Ø4.4 × 0.8 的引导台阶（兼储胶槽）。
# 只有长度躲不掉：AgentDock 的 PCB 只离地 5，用 M2.5×8；本机板底在 27.4，
# 螺杆必须跨过 25.2 mm 的板下空间 → 只能用 **M2.5×30 级**的长螺丝。
# 为了让「买到哪个长度都能用」，螺母**不推到腔底，而是坐在柱脚上方 0.8**
# （NUT_PUSH = 0，顶盖倒放、靠重力定位再点胶）：
#   柱脚 29.19 → 螺母 29.99–33.99，腔顶 38.19 → 尖端可用区间 32.0–37.7，
#   即 M2.5×30（尖端 32.2，啮合 2.2）到 M2.5×35（尖端 37.2，啮合 4.0）都行。
SCREW_LEN = 35                # 按 M2.5×35 校核（M2.5×30 也能用，见自检）
SCREW_D = 2.5                 # 螺杆公称直径（只用于公差链自检）
SCREW_PASS_D = 3.8            # 凸台过孔：给 PCB 孔位偏差留 ±0.65
HEAD_D, HEAD_T = 6.0, 2.2     # 螺丝头沉孔（从底面进）
HEAD_CONE_H = 1.3             # 沉孔底 → 过孔的 45° 导向锥
POST_D = 8.0                  # 底座螺丝凸台直径（Ø6 沉孔外留 1.0 壁）
LID_POST_D = 6.0              # 顶盖立柱直径（不跟着加粗，见 AgentDock 的教训）
GUSSET_W = 2.4                # 凸台 ↔ 内壁 / 隔板的连接筋宽
NUT_OD = 3.5                  # 滚花铜螺母外径（M2.5 × L4.0，通孔）
NUT_D, NUT_L = NUT_OD + 0.3, 4.0   # 螺母孔 Ø3.8（0.15/边胶层）
# 螺母孔深 9.0：柱脚 29.19 → 腔顶 38.19。螺母坐在孔底（柱脚上方 0.8），
# 占 29.99–33.99；上面 4.2 的空腔留给螺杆余量（M2.5×35 尖端 37.20）。
NUT_DEPTH = 9.0
NUT_STEP_D, NUT_STEP_T = 4.4, 0.8  # 柱脚处的引导台阶（同 AgentDock）

# --- 顶盖开口 -------------------------------------------------------------
KEY_WIN = 19.0                # 键窗边长（1u 键帽 18.2 + 下沉余量）
KEY_WIN_R = 2.0
LID_WEB_W = 1.0               # 两键窗之间只有 19.806−19.0 = 0.81 的窄条
LID_WEB_H = 5.0               # 整条加厚成 5.0 高的筋（照 AgentDock 的做法：
                              # 顶板底下的加强肋，外面看不见；0.81 是两窗之间
                              # 的全部宽度，所以只能加高不能加宽）
# 顶板底下还有两条沿 Y 的加强肋（同样在顶板底下、面板看不见）：
#   顶板 2.0 跨 96 × 40，四周只有 1.8 高的凸边框（+ 1.5 亚克力面板）撑着，
#   两条肋把 95 的长向自由跨距切成 ~74，中间那段又有键间竖筋顶着；
#   冲击/挤压时顶板和贴在上面的亚克力不容易弯。
#   X 位置挑在键窗（17.65–56.46）和两颗麦（93.5–97.9）之外的空档。
LID_RIB_T = 1.2               # 肋厚
LID_RIB_H = 5.0               # 肋高（挂在顶板底下）
LID_RIB_X = (10.0, 85.0)      # 肋中心 X
# 状态灯 SK6812 在**两个大键中间**靠 +Y 边（外壳 38.84 / 32.69），
# 它离 2 号键窗的 +Y 边只有 3.7，集光口用 Ø6（Ø7 只剩 0.2 的薄壁）。
LED_PORT_D0, LED_PORT_T0 = 6.0, 0.4        # 导光孔第 1 级（集光口，顶板底面起）
LED_PORT_D1, LED_PORT_T1 = 4.6, 0.4        # 第 2 级
LED_EXIT_D = 3.4                           # 出光孔
# 充电指示灯（LED1，红色 1206，板顶面中心见 pcb_model.chgled）：它靠在
# +Y 边（局部 Y 37.64 → 外壳 40.24，离内壁 3.3），所以集光口只能做 Ø4.2，
# 否则会切穿内壁；小孔比状态灯小一圈（Ø2.8），不影响看清。
CHG_PORT_D0, CHG_PORT_T0 = 4.2, 1.0        # 内侧集光口
CHG_EXIT_D = 2.8                           # 出光孔（面板上开 Ø3.0）
# 麦克风导声管：顶出声 MEMS 麦，声孔在顶面（z=2.496），离顶盖底面 10.4。
# 从顶盖下表面伸一根 Ø4.4/Ø1.6 的管子到声孔上方 0.5（中间夹泡棉环密封），
# 这样麦只“听”顶盖上的 Ø1.6 小孔，不会收到腔体里的喇叭声。
# 一个孔够不够（每颗麦单独一孔，这是 MEMS 的标准接法）：
#   * 麦本身的声孔只有 Ø0.35（pcb_model 按顶面最小内圈量出来的），
#     Ø2.0 内孔 = 33 倍面积、Ø2.2 面板孔 = 40 倍，瓶颈始终在麦自己身上；
#   * 管子 Ø2.0×11.4 + 前端 1 mm³ 小腔的声学上限 f0 = 1/(2π√(M·C)) ≈ 27 kHz，
#     在语音带（300–3400 Hz，齿音到 8 kHz）里完全透明，不会发闷；
#     粘性边界层在 8 kHz 只有 0.8 µm（比半径小 1000 倍），损耗可忽略；
#   * **每颗麦只开一个孔**：孔多不等于灵敏，反而会把腔体里的喇叭声/风噪
#     灌进同一个前腔；要再大就直接加大这一个孔，不要在侧壁另开栅（那样
#     麦听到的是机身内部的混响，还会破坏两颗麦的阵列相位）。
MIC_TUBE_D, MIC_TUBE_BORE = 4.4, 2.0
MIC_TUBE_GAP = 0.5            # 管子下端与麦顶面的间隙（夹泡棉）
# 轻触按键 SW2（板顶局部 90.30/21.72，5.2×5.2，顶面 2.84）**不开口**：
# 顶面离顶盖下表面还有 10.7，要从外面按到必须拆壳（故意做成防误触）。

# --- 顶盖定位止口 ---------------------------------------------------------
LIP_T, LIP_H, LIP_GAP = 1.2, 3.0, 0.15
LIP_NOTCH = 2.6               # 止口在立柱周围的让位（NOTCH 半径 = 3 + 2.6）

# --- 亚克力面板（照 AgentDock：顶盖一圈凸边框 + 面板嵌进去）----------------
# 顶盖外圈抬高 RIM_H 成一道凸边框，边框内圈就是面板的窝：面板 1.5 + 背胶
# 0.16 贴进去后，面板顶面比边框低 PANEL_RECESS，边框包边、防磕碰。
# 面板开孔（2 键窗 / 2 麦孔 / 2 导光孔）全部从同一套外壳参数派生，
# `Panel.dxf` 永远和顶盖一致。
LAYER_H = 0.2                 # 打印层高（边框高按它向上取整）
RIM_W = 2.6                   # ±Y 与 -X 侧边框宽（面板到外壳外缘的 inset）
RIM_W_MIC = 2.0               # +X 侧（麦克风端）收窄到 2.0：两颗麦声孔在外壳
                              # X 95.35/95.73，离内壁只有 1.8–2.0，边框 2.6 的话
                              # 面板 φ1.8 麦孔只剩 0.5 的亚克力边，切不断也容易崩
PANEL_T = 1.5                 # 面板材料厚（嘉立创：亚克力/PC 1.5 mm）
PANEL_TAPE = 0.16             # 背胶厚（皇冠 #513，0.16 mm PET 双面胶）
PANEL_STACK = PANEL_T + PANEL_TAPE            # = 1.66
RIM_H = math.ceil(PANEL_STACK / LAYER_H) * LAYER_H   # = 1.80
Z_RIM_TOP = Z_TOP + RIM_H     # 边框上表面 = 44.70
PANEL_RECESS = RIM_H - PANEL_STACK            # 面板顶面低于边框 = 0.14
PANEL_GAP = 0.15              # 面板与边框内壁的单边间隙
# 两个键窗只隔 19.806−19.0 = 0.81，面板按顶盖单边放大 0.05 → 只剩 0.71 的
# 亚克力连接筋（下面有顶盖的竖筋顶着，装上后不受力，但切割/拿取要当心），
# 所以只敢放 0.05，而不是 AgentDock 的 0.10。
PANEL_KEY_PAD = 0.05
PANEL_LED_CUT = 3.6           # ≥ 顶盖状态灯出光孔 Ø3.4
PANEL_CHG_CUT = 3.0           # ≥ 顶盖充电灯出光孔 Ø2.8
PANEL_MIC_CUT = 2.2           # ≥ 顶盖麦克风导声管内孔 Ø2.0；贴前务必把这两个
                              # 孔（和两个导光孔）位置的背胶除掉，否则 0.16 的
                              # 胶膜盖在声孔上会把麦闷掉一大截高频

def rim_inner(L: "Layout"):
    """凸边框内圈（= 面板窝）: (x0, y0, x1, y1, r)。顶盖与面板共用。"""
    return (RIM_W, RIM_W, L.out_w - RIM_W_MIC, L.out_d - RIM_W,
            max(L.out_r - RIM_W, 0.5))

# --- USB-C 开口 -----------------------------------------------------------
USB_WIN_PAD = 0.6             # 面板开口相对插头空腔的单边余量
USB_WIN_R = 1.4
# USB-C 座体前脸（8.94 × 4.16）比插头腔（8.40 × 2.66）高，而座体只比板边
# 探出 0.70（CLEAR 1.0 → 离内壁只剩 0.30）。PCB 若被螺丝拽到极限（±0.65），
# 座体会顶到壁。所以在壁的内侧再开一圈 11.3 × 5.56 × 0.6 的让位台阶：
# 外 0.8 保持干净的小窗口，内侧容得下座体 ±0.65 的偏移。
# 单边 1.45 是算出来的下限：台阶四角带 R1.9 圆角，座体底面（世界 z
# 23.986）落在台阶底边（z 23.766）上方 0.22 → 圆角把台阶在那里的可用
# 宽度收小了 √(2×1.9×0.22) ≈ 0.91，1.3 的余量不够（当时实测余料
# 0.016 mm³，CI 自检报错）；1.45 在最坏偏移下余料 0.000。
USB_RELIEF, USB_RELIEF_T = 1.45, 0.6

# --- 拨动开关窗口 ---------------------------------------------------------
SW_TRAVEL = 3.4               # SK-12E12 拨柄总行程（模型里偏移 1.65 = 一半）
SW_SLOT_PAD = 0.5             # 两端各留 0.5
SW_WIN_PAD_Z = 0.4            # 窗口高度方向余量

# --- 其他细节 -------------------------------------------------------------
# 4 个 Ø10 × 0.6 沉槽：贴硅胶脚垫防滑，也吸掉喇叭工作时传到桌面的振动。
PAD_D, PAD_T = 10.0, 0.6      # Ø10 × 0.6 定位沉槽
PAD_POS = ((20.0, 8.0), (86.0, 8.0), (20.0, 37.2), (86.0, 37.2))
                              # 位置避开 4 个螺丝沉孔（Ø6 中心在 X 5.41 /
                              # 94.41、Y 5.60 / 39.60，半径 3）和喇叭栅
LANYARD_D = 5.0               # 挂绳孔（+X 侧壁，Ø5，四周全在实体壁里）
LANYARD_Y, LANYARD_Z = 22.59, 33.0  # 外壳坐标（+X 端那 7 mm 尾巴就是它）

# 板底焊点净空：底座上任何顶到 PCB 底面的特征（凸台/电池仓壁/连接筋），
# 都要在 XY 上离「板底几何」≥ SOLDER_CLEAR（STEP 里只有 Ø0.6 金属脚，
# 实际焊完的锡包比脚粗 0.5–0.8）。
SOLDER_CLEAR = 1.0

OUT = Path(__file__).resolve().parent / "output"
HERE = Path(__file__).resolve().parent


# ===========================================================================
# 2. 布局：把 PCB 局部坐标换算到外壳坐标
# ===========================================================================
@dataclass
class Layout:
    m: pcb_model.PcbModel

    def __post_init__(self):
        x0, y0, _, x1, y1, _ = self.m.board
        self.dx = WALL_X + CLEAR - x0          # PCB 局部 X → 外壳 X
        self.dz = Z_PCB_BOT                    # PCB 局部 Z → 外壳 Z
        self.dy = WALL + CLEAR - y0            # PCB 局部 Y → 外壳 Y
        # 内腔就是一整块圆角矩形（没有前脸喇叭腔了）
        self.out_d = (y1 - y0) + 2 * (WALL + CLEAR)
        self.cav_y0 = WALL
        self.cav_y1 = self.out_d - WALL

        # 喇叭：板下左前角，30(X) × 7.3(Y) × 20(Z)，朝 -Y 出声
        self.spk_x0 = SPK_X0
        self.spk_x1 = SPK_X0 + SPK_TX
        self.spk_y0 = WALL + SPK_FOAM
        self.spk_y1 = self.spk_y0 + SPK_TY
        self.spk_z0 = FLOOR
        self.spk_z1 = FLOOR + SPK_TZ

        # 电池仓：和喇叭在 Y 上错开（喇叭 Y 2.6–9.9 / 电池 Y 12.2–31.8），
        # 所以 X 上可以重叠，-X 壁直接和喇叭仓的 -X 筋对齐
        self.bay_x0 = self.spk_x0 - SPK_GAP        # 与喇叭仓 -X 筋同面
        pcb_chain = (x1 - x0) + 2 * (WALL_X + CLEAR)
        bay_chain = self.bay_x0 + BATT_L + 2 * BATT_PAD + BAY_WALL + WALL_X
        self.out_w = max(pcb_chain, bay_chain)
        self.bay_x1 = self.bay_x0 + BATT_L + 2 * BATT_PAD
        self.bay_y0 = self.spk_y1 + SPK_GAP + CRADLE_T   # 喇叭后筋后表面
        self.bay_y1 = self.bay_y0 + BATT_D + 0.6

        self.cav_r = self.m.corner_radius + CLEAR
        self.out_r = self.cav_r + WALL
        self.z_pcb1 = self.dz + self.m.thickness

    def X(self, x):  return x + self.dx
    def Y(self, y):  return y + self.dy
    def Z(self, z):  return z + self.dz
    def XY(self, x, y): return (x + self.dx, y + self.dy)

    @property
    def cav(self):
        """内腔（外壳坐标）——顶盖止口、底座挖空都按它走。"""
        return (WALL_X, WALL, self.out_w - WALL_X, self.out_d - WALL)

    @property
    def cav_all(self):
        return self.cav


# ===========================================================================
# 3. 造型小工具
# ===========================================================================
def plate(x0, y0, x1, y1, z0, z1, r=0.0):
    """圆角矩形板：XY 范围 [x0,x1]×[y0,y1]，Z 范围 [z0,z1]。"""
    w, d = x1 - x0, y1 - y0
    sk = RectangleRounded(w, d, r) if r > 0 else Rectangle(w, d)
    return Pos((x0 + x1) / 2, (y0 + y1) / 2, z0) * extrude(sk, z1 - z0)


def cyl(x, y, z0, z1, r):
    return Pos(x, y, z0) * Cylinder(r, z1 - z0,
                                    align=(Align.CENTER, Align.CENTER, Align.MIN))


def cone(x, y, z0, z1, r0, r1):
    """截锥：z0 处半径 r0，z1 处半径 r1（螺丝沉孔 → 过孔的导向锥）。"""
    return Pos(x, y, z0) * Cone(r0, r1, z1 - z0,
                                align=(Align.CENTER, Align.CENTER, Align.MIN))


def slot_x(x0, x1, y_c, z_c, y_span, z_span, r):
    """在**法线沿 X** 的墙上开圆角矩形槽（从 x0 挖到 x1）。"""
    return (Pos(x0, y_c, z_c) * Rot(0, 90, 0)
            * extrude(RectangleRounded(z_span, y_span, r), x1 - x0))


def slot_y(y0, y1, x_c, z_c, x_span, z_span, r):
    """在**法线沿 Y** 的墙上开圆角矩形槽（从 y0 挖到 y1）。"""
    return (Pos(x_c, y0, z_c) * Rot(-90, 0, 0)
            * extrude(RectangleRounded(x_span, z_span, r), y1 - y0))


def cyl_x(x0, x1, y, z, r):
    """沿 **X** 的圆柱（轴线高 z、横向 y，从 x0 到 x1）。"""
    return (Pos(min(x0, x1), y, z) * Rot(0, 90, 0)
            * Cylinder(r, abs(x1 - x0),
                       align=(Align.CENTER, Align.CENTER, Align.MIN)))


_chk = cyl_x(10.0, 30.0, 0.0, 0.0, 1.0)
assert abs(_chk.bounding_box().min.X - 10.0) < 1e-6 \
    and abs(_chk.bounding_box().max.X - 30.0) < 1e-6, "cyl_x 映射错误"


# 自检：朝向映射写错的话后面所有开口都会偏 → 先断言
_chk = Pos(0, 0, 0) * Rot(-90, 0, 0) * extrude(RectangleRounded(11.5, 3.5, 1.5), 3.0)
assert abs(_chk.bounding_box().max.Y - 3.0) < 1e-6, "Rot(-90,0,0) 映射错误"
assert abs(_chk.bounding_box().max.X - 5.75) < 1e-6, "槽口草图宽高映射错误"


def sw_slot_x(L: "Layout") -> tuple[float, float]:
    """拨动开关窗口在 PCB 局部坐标下的 X 范围（x0, x1）。

    窗口中心取**开关电气中心**（本体 X 中心），宽度按拨柄两端极限包络：
    模型里拨柄停在行程一端（偏离 1.65 ≈ 行程一半），按拨柄包围盒居中开槽会
    让窗口偏 1.65，柄拨到另一端就顶壁。
    """
    lv, sw = L.m.switch["lever"], L.m.switch["body"]
    c_sw = (sw[0] + sw[3]) / 2
    c_lv = (lv[0] + lv[3]) / 2
    if c_lv >= c_sw:                            # 停在右极限 → 往左走满一行程
        lo, hi = lv[0] - SW_TRAVEL, lv[3]
    else:                                       # 停在左极限 → 往右走满一行程
        lo, hi = lv[0], lv[3] + SW_TRAVEL
    half = max(c_sw - lo, hi - c_sw) + SW_SLOT_PAD
    return c_sw - half, c_sw + half


def gusset_rects(L: "Layout"):
    """每个螺丝凸台朝最近的两面内腔壁各一条连接筋（**外壳坐标**）。

    凸台中心到内腔壁只有 4.0（= CLEAR 1.0 + 孔距板边 3.0），Ø8 凸台刚好与
    内腔壁相切。纯相切在布尔运算里会留零厚度接缝，所以**显式加一条 2.4 宽、
    伸进壁里 1.0 的连接筋**，既消掉相切、又给螺丝柱加侧向刚度。
    """
    x_lo, x_hi = WALL_X - 1.0, L.out_w - WALL_X + 1.0
    y_lo, y_hi = WALL - 1.0, L.out_d - WALL + 1.0
    out = []
    for hx, hy, _ in L.m.mount_holes:
        x, y = L.XY(hx, hy)
        if hx < 47.5:
            out.append((f"筋@{x:.0f},{y:.0f}→-X壁",
                        x_lo, y - GUSSET_W / 2, x, y + GUSSET_W / 2))
        else:
            out.append((f"筋@{x:.0f},{y:.0f}→+X壁",
                        x, y - GUSSET_W / 2, x_hi, y + GUSSET_W / 2))
        if hy < 20.0:
            out.append((f"筋@{x:.0f},{y:.0f}→-Y壁",
                        x - GUSSET_W / 2, y_lo, x + GUSSET_W / 2, y))
        else:
            out.append((f"筋@{x:.0f},{y:.0f}→+Y壁",
                        x - GUSSET_W / 2, y, x + GUSSET_W / 2, y_hi))
    return out


def inner_walls(L: "Layout"):
    """底板上所有从内底长起来的内部墙：(名字, x0, y0, x1, y1, z_top)。

    **外壳坐标**，build_base 与自检探针共用同一份数据，不会脱节。
    每个 z_top 都已经按「板下插件让位」核过：

    * 喇叭定位筋 / 隔板（14.0）都矮于键体板下部分（26.09）和 2 号键体
      （外壳 X 39.99–53.99）；
    * 电池仓 +Y 侧壁和 -Y 侧壁的靠后一段拉到 27.40，兼作 PCB 中部支撑，
      这两段在 Y 上都不碰任何板下零件（接线座在 Y 37.55+/2.65–8.65）。
    """
    g, t = SPK_GAP, CRADLE_T
    sx0, sx1 = L.spk_x0, L.spk_x1
    y0w = L.spk_y0
    rear = L.bay_y0                    # 喇叭后筋后表面 = 电池仓 -Y 内壁
    x0, x1, y0, y1 = L.bay_x0, L.bay_x1, L.bay_y0, L.bay_y1
    low = FLOOR + CRADLE_H
    full = Z_PCB_BOT
    tall = FLOOR + BAY_LOW_H
    return [
        # 喇叭仓：-X / +X 两面定位筋（-Y 就是前壁，+Y 后面另有筋）
        ("喇叭筋-X", sx0 - g - t, WALL, sx0 - g, rear, low),
        ("喇叭筋+X", sx1 + g, WALL, sx1 + g + t, rear, low),
        # 喇叭后筋 = 电池仓 -Y 壁：键体下面只能矮，过了 2 号键体再拉满
        ("喇叭后筋/仓-Y壁(矮)", sx0 - g - t, rear - t, BAY_TALL_FROM_X, rear, tall),
        ("喇叭后筋/仓-Y壁(高)", BAY_TALL_FROM_X, rear - t, x1 + BAY_WALL, rear, full),
        # 电池仓两端壁 + +Y 壁（都顶到板底，兼 PCB 支撑）
        ("电池仓-X壁", x0 - BAY_WALL, y0, x0, y1 + BAY_WALL, full),
        ("电池仓+X壁", x1, y0, x1 + BAY_WALL, y1 + BAY_WALL, full),
        ("电池仓+Y壁", x0 - BAY_WALL, y1, x1 + BAY_WALL, y1 + BAY_WALL, full),
    ]


def support_probes_local(L: "Layout"):
    """底座上所有伸进「板下插件区」的特征，按 SOLDER_CLEAR 扩大后的探针。

    只取真正伸进 ``[below_board_min_z-0.5, 0]`` 这个窗口的部分：矮墙
    （如喇叭筋 9.4、电池仓矮壁 14）离板底还有十几 mm，不算数。
    """
    m = L.m
    z0, z1 = m.below_board_min_z - 0.5, 0.0
    probes = [(f"螺丝凸台{i}", cyl(hx, hy, z0, z1, POST_D / 2 + SOLDER_CLEAR))
              for i, (hx, hy, _) in enumerate(m.mount_holes, 1)]
    src = [(n, x0, y0, x1, y1, zt) for n, x0, y0, x1, y1, zt in inner_walls(L)]
    src += [(n, x0, y0, x1, y1, Z_PCB_BOT) for n, x0, y0, x1, y1 in gusset_rects(L)]
    for name, x0, y0, x1, y1, ztop in src:
        tz = min(ztop - L.dz, z1)
        if tz <= z0:
            continue                                    # 整个墙都在窗口以下
        probes.append((name, plate(x0 - SOLDER_CLEAR, y0 - SOLDER_CLEAR,
                                   x1 + SOLDER_CLEAR, y1 + SOLDER_CLEAR, z0, tz)))
    return probes


# ===========================================================================
# 4. 底座
# ===========================================================================
def build_base(L: Layout):
    m = L.m
    cx0, cy0, cx1, cy1 = L.cav

    # 4.1 外形 + 内腔（一整块圆角矩形，没有隔板了）
    ax0, ay0, ax1, ay1 = L.cav_all
    base = plate(0, 0, L.out_w, L.out_d, 0, Z_LID_BOT, L.out_r)
    base -= plate(ax0, ay0, ax1, ay1, FLOOR, Z_LID_BOT + 1.0, L.cav_r)

    # 4.2 四角螺丝凸台 + 连接筋
    for hx, hy, _ in m.mount_holes:
        x, y = L.XY(hx, hy)
        base += cyl(x, y, FLOOR, Z_PCB_BOT, POST_D / 2)
    for name, x0g, y0g, x1g, y1g in gusset_rects(L):
        base += plate(x0g, y0g, x1g, y1g, FLOOR, Z_PCB_BOT, r=0)

    # 4.2b 螺丝过孔 + 头部沉孔 + 导向锥（必须在加完筋之后切）
    for hx, hy, _ in m.mount_holes:
        x, y = L.XY(hx, hy)
        base -= cyl(x, y, -0.5, Z_PCB_BOT, SCREW_PASS_D / 2)
        base -= cyl(x, y, -0.5, HEAD_T, HEAD_D / 2)
        base -= cone(x, y, HEAD_T, HEAD_T + HEAD_CONE_H,
                     HEAD_D / 2, SCREW_PASS_D / 2)

    # 4.3 喇叭仓 + 电池仓的内部墙（数据与自检探针同源，见 inner_walls）
    walls = inner_walls(L)
    for name, x0, y0, x1, y1, ztop in walls:
        base += plate(x0, y0, x1, y1, FLOOR, ztop, r=0)

    # 4.3b 走线：不另开缺口。内部墙最高 27.4（电池仓 +Y 侧），不需要跨线；
    #   喇叭/电池的线直接从仓壁上方翻过去接板下的 PH2.0 接线座：
    #   * 喇叭线 → 往上跨过喇叭后筋（只有 23.1）→ 喇叭接线座（X 22.3–28.3 / Y 37.6–42.2）
    #   * 电池线 → 往前跨过电池仓矮壁（15.6）→ 电池接线座（X 51.6–56.2 / Y 2.7–8.7）
    # 这样仓壁保持完整（不切细缝），也不会有线被顶盖止口压住。

    # 4.4 前壁出音栅：8 条竖槽，全部落在喇叭 30×20 正面内（X 13.4–42.6），
    #     槽口四周留 3 mm 边框给 1 mm EVA 泡棉垫压紧密封。
    gr_xc = (L.spk_x0 + L.spk_x1) / 2
    gr_zc = (L.spk_z0 + L.spk_z1) / 2
    for i in range(GR_N):
        xc = gr_xc + (i - (GR_N - 1) / 2) * GR_PITCH
        base -= slot_y(-0.5, WALL + 0.5, xc, gr_zc, GR_W, GR_H, r=1.0)

    # 4.5 侧壁开口
    # --- USB-C（-X 端壁）：以「插头空腔」定位；外侧小窗口 + 内侧让位台阶
    cv = m.usb["cavity"]
    y_c, z_c = L.Y((cv[1] + cv[4]) / 2), L.Z((cv[2] + cv[5]) / 2)
    base -= slot_x(-0.5, WALL_X - USB_RELIEF_T,
                   y_c, z_c,
                   y_span=(cv[4] - cv[1]) + 2 * USB_WIN_PAD,
                   z_span=(cv[5] - cv[2]) + 2 * USB_WIN_PAD, r=USB_WIN_R)
    base -= slot_x(WALL_X - USB_RELIEF_T - 0.01, WALL_X + 0.5,
                   y_c, z_c,
                   y_span=(cv[4] - cv[1]) + 2 * USB_RELIEF,
                   z_span=(cv[5] - cv[2]) + 2 * USB_RELIEF, r=USB_WIN_R + 0.5)

    # --- 拨动开关拨柄（+Y 端壁）：窗口中心 = 电气中心，包住两端行程
    lv = m.switch["lever"]
    sx0l, sx1l = sw_slot_x(L)
    base -= slot_y(L.out_d - WALL - 0.5, L.out_d + 0.5,
                   L.X((sx0l + sx1l) / 2), L.Z((lv[2] + lv[5]) / 2),
                   x_span=sx1l - sx0l, z_span=(lv[5] - lv[2]) + 2 * SW_WIN_PAD_Z,
                   r=1.2)

    # --- 挂绳孔（+X 端壁）：Ø5，位置见 LANYARD_*
    hole = Pos(L.out_w - WALL_X, LANYARD_Y, LANYARD_Z) * Rot(0, 90, 0) * \
        Cylinder(LANYARD_D / 2, WALL_X + 2.0,
                 align=(Align.CENTER, Align.CENTER, Align.MIN))
    base -= hole

    # 4.6 脚垫定位沉槽（Ø10 × 0.6，贴硅胶脚垫）
    for px, py in PAD_POS:
        base -= cyl(px, py, -0.5, PAD_T, PAD_D / 2)
    return base


# ===========================================================================
# 5. 顶盖
# ===========================================================================
def contact_z_local(m: pcb_model.PcbModel, hx: float, hy: float) -> float:
    """立柱脚能落到的高度（PCB 局部 Z）= 该角半径内最高点 + 0.2。"""
    return max(m.z_top, m.max_z_near(hx, hy, LID_POST_D / 2 + 0.3) + 0.2)


def nut_bottom_local(m: pcb_model.PcbModel) -> float:
    """四角螺母盲孔底面（PCB 局部 Z，统一高度）= 四角接触点最高者。"""
    return max(contact_z_local(m, hx, hy) for hx, hy, _ in m.mount_holes)


def build_lid(L: Layout):
    m = L.m
    cx0, cy0, cx1, cy1 = L.cav_all
    z_nut = L.Z(nut_bottom_local(m))

    # 5.1 顶板 + 一圈凸边框（亚克力面板的窝，照 AgentDock）+ 定位止口
    #     边框：外圈抬高 RIM_H（= 面板 + 背胶向上取整到整层），面板贴进去后
    #     顶面比边框低 PANEL_RECESS（0.14），边框包边、防磕碰，同时是顶板
    #     外圈的一道加强梁；边框内壁就是面板的定位尺寸。
    lid = plate(0, 0, L.out_w, L.out_d, Z_LID_BOT, Z_TOP, L.out_r)
    rx0, ry0, rx1, ry1, r_in = rim_inner(L)
    cx, cy = L.out_w / 2, L.out_d / 2
    rim_sk = (Pos(cx, cy) * RectangleRounded(L.out_w, L.out_d, L.out_r)
              - Pos((rx0 + rx1) / 2, (ry0 + ry1) / 2)
              * RectangleRounded(rx1 - rx0, ry1 - ry0, r_in))
    lid += Pos(0, 0, Z_TOP - 0.5) * extrude(rim_sk, RIM_H + 0.5)

    r_out = L.cav_r - LIP_GAP
    lip = plate(cx0 + LIP_GAP, cy0 + LIP_GAP, cx1 - LIP_GAP, cy1 - LIP_GAP,
                Z_LID_BOT - LIP_H, Z_LID_BOT + 0.1, r_out)
    lip -= plate(cx0 + LIP_GAP + LIP_T, cy0 + LIP_GAP + LIP_T,
                 cx1 - LIP_GAP - LIP_T, cy1 - LIP_GAP - LIP_T,
                 Z_LID_BOT - LIP_H - 1.0, Z_LID_BOT + 1.0,
                 max(r_out - LIP_T, 0.5))
    for hx, hy, _ in m.mount_holes:
        x, y = L.XY(hx, hy)
        lip -= cyl(x, y, Z_LID_BOT - LIP_H - 1.0, Z_LID_BOT + 1.0,
                   LID_POST_D / 2 + LIP_NOTCH)
    # 隔板已经放到喇叭仓那侧（不高过 BAY_LOW_H / CRADLE_H），止口不需要再断开
    lid += lip

    # 5.2 四根立柱 + 螺母盲孔（螺母从柱脚推入，顶到腔底天花板）
    for hx, hy, _ in m.mount_holes:
        x, y = L.XY(hx, hy)
        foot = L.Z(contact_z_local(m, hx, hy))
        lid += cyl(x, y, foot, Z_LID_BOT + 0.2, LID_POST_D / 2)
        lid -= cyl(x, y, foot - 0.5, z_nut + NUT_DEPTH, NUT_D / 2)
        lid -= cyl(x, y, foot - 0.5, foot + NUT_STEP_T, NUT_STEP_D / 2)

    # 5.3 键位窗口 + 两窗之间的竖筋（同一块料加厚，不额外做细肋）
    kc = sorted(k["center"] for k in m.keys)
    for k in m.keys:
        x, y = L.XY(*k["center"])
        lid -= plate(x - KEY_WIN / 2, y - KEY_WIN / 2,
                     x + KEY_WIN / 2, y + KEY_WIN / 2,
                     Z_LID_BOT - 0.5, Z_TOP + 0.5, KEY_WIN_R)
    wxa = L.X(kc[0][0]) + KEY_WIN / 2
    wxb = L.X(kc[1][0]) - KEY_WIN / 2
    lid += plate(wxa, L.Y(kc[0][1]) - KEY_WIN / 2, wxb,
                 L.Y(kc[0][1]) + KEY_WIN / 2, Z_LID_BOT - LID_WEB_H, Z_LID_BOT + 0.1)

    # 5.3b 顶板底下的两条加强肋（沿 Y 通长，两端顶到止口内壁；外面的面板看不见）
    rib_y0 = WALL + LIP_GAP + LIP_T - 0.1
    rib_y1 = L.out_d - WALL - LIP_GAP - LIP_T + 0.1
    for rx in LID_RIB_X:
        lid += plate(rx - LID_RIB_T / 2, rib_y0, rx + LID_RIB_T / 2, rib_y1,
                     Z_LID_BOT - LID_RIB_H, Z_LID_BOT + 0.1, r=0)

    # 5.4 WS2812 阶梯导光孔（顶板底面起两级沉台 + Ø3.4 出光）
    lx, ly = L.XY(*m.led["center"])
    z_in = Z_LID_BOT - 0.1
    lid -= cyl(lx, ly, z_in, z_in + 0.1 + LED_PORT_T0, LED_PORT_D0 / 2)
    lid -= cyl(lx, ly, z_in, z_in + 0.1 + LED_PORT_T0 + LED_PORT_T1,
               LED_PORT_D1 / 2)
    lid -= cyl(lx, ly, z_in, Z_TOP + 0.5, LED_EXIT_D / 2)

    # 5.5 麦克风导声管（顶出声，声孔在 PCB 顶面）
    for mic in m.mics:
        x, y = L.XY(*mic["port"])
        tube_bot = L.Z(mic["top"]) + MIC_TUBE_GAP
        lid += cyl(x, y, tube_bot, Z_LID_BOT + 0.2, MIC_TUBE_D / 2)
        lid -= cyl(x, y, tube_bot - 0.5, Z_TOP + 0.5, MIC_TUBE_BORE / 2)

    # 5.6 充电指示灯（LED1）阶梯导光孔：它靠 +Y 边（离内壁 3.3 mm），
    #     集光口只能 Ø4.2，再叠一个 Ø2.8 出光孔。
    #     两颗麦中间的轻触按键 SW2（5.2×5.2，顶面 2.84）**不开孔**：顶面离
    #     顶盖下表面还有十几 mm，拆壳才能按。
    gx, gy = L.XY(*m.chgled["center"])
    lid -= cyl(gx, gy, z_in, z_in + 0.1 + CHG_PORT_T0, CHG_PORT_D0 / 2)
    lid -= cyl(gx, gy, z_in, Z_TOP + 0.5, CHG_EXIT_D / 2)
    return lid


# ===========================================================================
# 5b. 亚克力面板（嘉立创面板，照 AgentDock 的做法）
# ===========================================================================
# 面板贴在顶盖凸边框的内圈里，厚 PANEL_T + 背胶 PANEL_TAPE，四周单边
# PANEL_GAP。开孔统一从外壳参数派生，所以 DXF 永远不会和打印出来的顶盖走样：
#   * 2 个键窗 = 顶盖键窗单边放大 PANEL_KEY_PAD
#   * 状态灯 Ø3.6（≥ 顶盖 Ø3.4）/ 充电灯 Ø3.0（≥ 顶盖 Ø2.8）
#   * 2 个麦克风孔 Ø2.2（≥ 导声管 Ø2.0）
def panel_sketch(L: Layout):
    rx0, ry0, rx1, ry1, r_in = rim_inner(L)
    g = PANEL_GAP
    w = (rx1 - rx0) - 2 * g
    h = (ry1 - ry0) - 2 * g
    r = max(r_in - g, 0.5)
    sk = Pos((rx0 + rx1) / 2, (ry0 + ry1) / 2) * RectangleRounded(w, h, r)
    for k in L.m.keys:
        x, y = L.XY(*k["center"])
        a = KEY_WIN + 2 * PANEL_KEY_PAD
        sk -= Pos(x, y) * RectangleRounded(a, a, KEY_WIN_R + PANEL_KEY_PAD)
    lx, ly = L.XY(*L.m.led["center"])
    sk -= Pos(lx, ly) * Circle(PANEL_LED_CUT / 2)
    gx, gy = L.XY(*L.m.chgled["center"])
    sk -= Pos(gx, gy) * Circle(PANEL_CHG_CUT / 2)
    for mic in L.m.mics:
        x, y = L.XY(*mic["port"])
        sk -= Pos(x, y) * Circle(PANEL_MIC_CUT / 2)
    return sk


def build_panel(L: Layout):
    """面板实体（只用于渲染 / 干涉校验；实际制造看 Panel.dxf / Panel.stl）。"""
    return Pos(0, 0, Z_TOP + PANEL_TAPE) * extrude(panel_sketch(L), PANEL_T)


def export_panel_dxf(L: Layout, path: Path) -> None:
    """导出面板 2D 轮廓 + 开孔，直插嘉立创面板下单（DXF，1:1、单位 mm）。

    显式建 `PANEL` 图层：ExportDXF 默认只把实体挂到图层名上，不往 LAYER 表里
    注册，个别在线解析器（嘉立创上传预检）会因此报「图层不存在」。
    """
    exp = ExportDXF(unit=Unit.MM)
    exp.add_layer("PANEL")
    exp.add_shape(list(panel_sketch(L).faces()), layer="PANEL")
    exp.write(str(path))


# ===========================================================================
# 6. 装配体辅助（喇叭 / 电池包络，用于干涉与装配自检）
# ===========================================================================
def speaker_envelope(L: Layout):
    """20 × 30 × 7.3 腔体喇叭（C49247001）的包络（外壳坐标）。

    在板下左前角，正面（-Y）贴前壁、中间夹 SPK_FOAM 厚 EVA 泡棉垫。
    """
    return plate(L.spk_x0, L.spk_y0, L.spk_x1, L.spk_y1,
                 L.spk_z0, L.spk_z1, r=0)


def battery_envelope(L: Layout):
    """Ø19 × 69 的 18650 包络（含保护板/热缩），沿 X 横卧在电池仓里。"""
    xc = (L.bay_x0 + L.bay_x1) / 2
    yc = (L.bay_y0 + L.bay_y1) / 2
    return (Pos(xc - BATT_L / 2, yc, BATT_Z0 + BATT_D / 2) * Rot(0, 90, 0)
            * Cylinder(BATT_D / 2, BATT_L,
                       align=(Align.CENTER, Align.CENTER, Align.MIN)))


# ===========================================================================
# 7. 主流程
# ===========================================================================
def build(verbose: bool = True):
    m = pcb_model.load(verbose=verbose)
    L = Layout(m)
    t0 = time.time()
    if verbose:
        log(f"[{time.time() - t0:6.1f}s] build_base ...")
    base = build_base(L)
    if verbose:
        log(f"[{time.time() - t0:6.1f}s] build_base 完成，build_lid ...")
    lid = build_lid(L)
    if verbose:
        log(f"[{time.time() - t0:6.1f}s] build_lid 完成，build_panel ...")
    panel = build_panel(L)
    if verbose:
        log(f"[{time.time() - t0:6.1f}s] build_panel 完成（建模总耗时 {time.time() - t0:.1f}s）")
    return m, L, base, lid, panel


def main():
    t0 = time.time()
    m, L, base, lid, panel = build()
    OUT.mkdir(exist_ok=True)

    exports = [
        ("Base.step", lambda: export_step(base, str(OUT / "Base.step"))),
        ("Lid.step", lambda: export_step(lid, str(OUT / "Lid.step"))),
        ("Base.stl", lambda: export_stl(base, str(OUT / "Base.stl"))),
        ("Lid.stl", lambda: export_stl(lid, str(OUT / "Lid.stl"))),
        ("Base_lowres.stl", lambda: export_stl(base, str(OUT / "Base_lowres.stl"),
                                               tolerance=0.1, angular_tolerance=0.3)),
        ("Lid_lowres.stl", lambda: export_stl(lid, str(OUT / "Lid_lowres.stl"),
                                              tolerance=0.1, angular_tolerance=0.3)),
        ("Panel.step", lambda: export_step(panel, str(OUT / "Panel.step"))),
        ("Panel.stl", lambda: export_stl(panel, str(OUT / "Panel.stl"),
                                         tolerance=0.05, angular_tolerance=0.2)),
        ("Panel_lowres.stl", lambda: export_stl(panel, str(OUT / "Panel_lowres.stl"),
                                                tolerance=0.1, angular_tolerance=0.3)),
        ("Panel.dxf", lambda: export_panel_dxf(L, OUT / "Panel.dxf")),
    ]
    for name, fn in exports:
        t = time.time()
        fn()
        log(f"  导出 {name:16s} {time.time() - t:5.1f}s")
    pcb_model.dump(m, OUT / "pcb_report.json")

    # ---- 自检 ------------------------------------------------------------
    log("\n========== 尺寸自检 ==========")
    ok = True

    def chk(name, got, want, tol=0.01):
        nonlocal ok
        good = abs(got - want) <= tol
        ok &= good
        print(f"  {'✓' if good else '✗'} {name:22s} {got:9.3f}  (设计 {want:9.3f})",
              flush=True)

    bb = base.bounding_box()
    chk("Base X", bb.size.X, L.out_w)
    chk("Base Y", bb.size.Y, L.out_d)
    chk("Base Z", bb.max.Z, Z_LID_BOT)
    chk("Base 实体数", len(base.solids()), 1)
    bb = lid.bounding_box()
    chk("Lid X", bb.size.X, L.out_w)
    chk("Lid Y", bb.size.Y, L.out_d)
    chk("Lid 最低柱脚", bb.min.Z, L.Z(min(
        contact_z_local(m, hx, hy) for hx, hy, _ in m.mount_holes)))
    chk("Lid 顶面(边框)", bb.max.Z, Z_RIM_TOP)
    chk("Lid 实体数", len(lid.solids()), 1)
    bb = panel.bounding_box()
    rx0, ry0, rx1, ry1, _ = rim_inner(L)
    chk("Panel X", bb.size.X, (rx1 - rx0) - 2 * PANEL_GAP)
    chk("Panel Y", bb.size.Y, (ry1 - ry0) - 2 * PANEL_GAP)
    chk("Panel 厚", bb.size.Z, PANEL_T)
    chk("Panel 底面", bb.min.Z, Z_TOP + PANEL_TAPE)
    chk("Panel 顶面", bb.max.Z, Z_TOP + PANEL_STACK)
    chk("Panel 实体数", len(panel.solids()), 1)

    # PCB 与两件的精确干涉（把壳体逆平移到 PCB 局部坐标后求交）。
    # 整 compound 直接布尔交很慢，先用包围盒粗筛。
    back = Pos(-L.dx, -L.dy, -L.dz)
    pcb = import_step(str(m.path))
    pcb_solids = pcb.solids()
    for name, part in (("Base", base), ("Lid", lid)):
        t = time.time()
        log(f"  干涉检查 PCB ∩ {name} ...")
        pb = (back * part).bounding_box()
        v, n_hit = 0.0, 0
        for s in pcb_solids:
            sb = s.bounding_box()
            if (sb.min.X <= pb.max.X and pb.min.X <= sb.max.X
                    and sb.min.Y <= pb.max.Y and pb.min.Y <= sb.max.Y
                    and sb.min.Z <= pb.max.Z and pb.min.Z <= sb.max.Z):
                n_hit += 1
                inter = s & (back * part)
                if inter is not None:
                    v += sum(x.volume for x in inter.solids())
        log(f"    包围盒粗筛: {n_hit}/{len(pcb_solids)} 实体参与布尔")
        good = v < 0.01
        ok &= good
        print(f"  {'✓' if good else '✗'} PCB ∩ {name:17s} {v:9.4f} mm³"
              f"  （{time.time() - t:.0f}s）", flush=True)

    # ---- 底座 ∩ 顶盖：除 z=Z_LID_BOT 的贴合面外必须完全无干涉 ------------
    log("  干涉检查 Base ∩ Lid ...")
    v_bl = (base & lid)
    v_bl = 0.0 if v_bl is None else sum(x.volume for x in v_bl.solids())
    good = v_bl < 0.01
    ok &= good
    print(f"  {'✓' if good else '✗'} Base ∩ Lid           {v_bl:9.4f} mm³"
          f"  （止口 0.15 单边间隙）", flush=True)

    # ---- 面板：只靠 0.16 背胶贴在顶板上，不能咬进顶盖/底座 ---------------
    v_pl = (panel & lid) if (panel & lid) is not None else None
    v_pb = (panel & base) if (panel & base) is not None else None
    v_pl = 0.0 if v_pl is None else sum(x.volume for x in v_pl.solids())
    v_pb = 0.0 if v_pb is None else sum(x.volume for x in v_pb.solids())
    good = v_pl < 0.01 and v_pb < 0.01
    ok &= good
    print(f"  {'✓' if good else '✗'} Panel ∩ Lid {v_pl:7.3f} / Panel ∩ Base "
          f"{v_pb:6.3f} mm³", flush=True)

    # 面板四周嵌装间隙（对凸边框内圈，四边单边 PANEL_GAP）
    pb = panel.bounding_box()
    gaps = [pb.min.X - rx0, rx1 - pb.max.X,
            pb.min.Y - ry0, ry1 - pb.max.Y]
    good = all(abs(g - PANEL_GAP) < 0.005 for g in gaps)
    ok &= good
    print(f"  {'✓' if good else '✗'} 面板嵌装间隙 {min(gaps):.3f}…{max(gaps):.3f}"
          f"（设计单边 {PANEL_GAP:.2f}）", flush=True)

    # 面板顶面比边框低 PANEL_RECESS（边框包边、防磕碰）
    print(f"  {'✓' if PANEL_RECESS > 0 else '✗'} 面板顶面低于边框 "
          f"{PANEL_RECESS:.2f} mm（边框 {RIM_H:.1f} = 面板 {PANEL_T:.2f} + "
          f"背胶 {PANEL_TAPE:.2f} 向上取整到 {LAYER_H:.1f} 层）", flush=True)

    # 面板开孔必须 ≥ 顶盖对应开口（否则会被面板盖住）
    opens = [("键窗", KEY_WIN + 2 * PANEL_KEY_PAD, KEY_WIN),
             ("状态灯", PANEL_LED_CUT, LED_EXIT_D),
             ("充电灯", PANEL_CHG_CUT, CHG_EXIT_D),
             ("麦孔", PANEL_MIC_CUT, MIC_TUBE_BORE)]
    small = [f"{n} {p:.1f}<{d:.1f}" for n, p, d in opens if p < d - 1e-9]
    good = not small
    ok &= good
    print(f"  {'✓' if good else '✗'} 面板开孔 ≥ 顶盖开口："
          + "  ".join(f"{n} {p:.1f}≥{d:.1f}" for n, p, d in opens), flush=True)

    # ---- 螺丝通道自检 ----------------------------------------------------
    log("\n========== 螺丝通道自检 ==========")
    for i, (hx, hy, _) in enumerate(m.mount_holes, 1):
        x, y = L.XY(hx, hy)
        v_head = (cyl(x, y, 0.0, HEAD_T - 0.02, HEAD_D / 2 - 0.1) & base).volume
        v_pass = (cyl(x, y, 0.05, Z_PCB_BOT - 0.05,
                      SCREW_PASS_D / 2 - 0.1) & base).volume
        good = v_head < 0.01 and v_pass < 0.01
        ok &= good
        print(f"  {'✓' if good else '✗'} 螺丝 #{i} @({x:6.2f},{y:6.2f})  "
              f"沉孔余料 {v_head:6.3f} mm³   过孔余料 {v_pass:6.3f} mm³",
              flush=True)

    # ---- 螺母 / 螺丝长度自检 ----------------------------------------------
    # 螺母坐在柱脚上方 NUT_STEP_T（不推到腔顶）：这样螺杆多余的长度有地方去，
    # 30–36 mm 的螺丝都能用，不用卡死一个长度。
    log("\n========== 螺母 / 螺丝长度自检 ==========")
    z_seat = L.Z(nut_bottom_local(m)) + NUT_DEPTH    # 腔顶
    z_nut_bot = L.Z(nut_bottom_local(m)) + NUT_STEP_T
    z_nut_top = z_nut_bot + NUT_L
    z_tip = HEAD_T + SCREW_LEN                       # 螺丝尖端（按 SCREW_LEN 校核）
    eng = min(z_tip, z_nut_top) - z_nut_bot          # 实际啮合长度
    for i, (hx, hy, _) in enumerate(m.mount_holes, 1):
        x, y = L.XY(hx, hy)
        foot = L.Z(contact_z_local(m, hx, hy))
        # 螺母（Ø3.4 探针）在腔里必须是空的
        v = (cyl(x, y, z_nut_bot + 0.05, z_nut_top - 0.05,
                 NUT_OD / 2 - 0.05) & lid).volume
        good = v < 0.01
        ok &= good
        print(f"  {'✓' if good else '✗'} 螺母 #{i} @({x:6.2f},{y:6.2f})  "
              f"柱脚 z={foot:5.2f} → 螺母 {z_nut_bot:.2f}–{z_nut_top:.2f}  "
              f"腔顶 {z_seat:.2f}  余料 {v:6.3f} mm³", flush=True)
    # 可用螺丝长度区间：尖端要 ≥ 螺母底 +2，且 ≤ 腔顶 -0.5
    lo = z_nut_bot + 2.0 - HEAD_T
    hi = z_seat - 0.5 - HEAD_T
    good = eng >= 2.0 and z_tip <= z_seat - 0.5 and hi >= lo
    ok &= good
    print(f"  {'✓' if good else '✗'} M2.5×{SCREW_LEN}：尖端 z={z_tip:.2f}，"
          f"啮合 {eng:.2f} mm，离腔顶 {z_seat - z_tip:.2f} mm", flush=True)
    print(f"     螺母 29.99–33.99 / 腔顶 38.19 → 可用螺杆长 {lo:.1f}–{hi:.1f} mm"
          f"（即 M2.5×30 ~ ×35 都行；螺母靠重力坐在柱脚上方 0.8 再点胶）",
          flush=True)

    # ---- 装配公差预算 ----------------------------------------------------
    log("\n========== 装配公差预算 ==========")
    slack_pass = (SCREW_PASS_D - SCREW_D) / 2
    slack_head = (HEAD_D - 4.6) / 2
    slack_nut = (NUT_D - SCREW_D) / 2
    span = max(h[0] for h in m.mount_holes) - min(h[0] for h in m.mount_holes)
    shrink = 0.004 * span
    for name, s, why in [
        ("底座过孔 Ø%.1f" % SCREW_PASS_D, slack_pass, "吸收 PCB 孔位偏差"),
        ("沉孔 Ø%.1f" % HEAD_D, slack_head, "螺丝头横向余量"),
        ("螺母腔 Ø%.1f" % NUT_D, slack_nut, "螺杆进螺母的余量"),
    ]:
        print(f"     {name:12s} 单边 {s:4.2f} mm   {why}", flush=True)
    print(f"     板侧只留 0.10 mm（Ø2.7 孔 / Ø2.5 螺杆）→ 螺杆跟着 PCB 孔走",
          flush=True)
    print(f"     打印收缩估算 0.4 %@{span:.0f} mm ≈ {shrink:.2f} mm", flush=True)
    good = slack_pass >= 0.35 and slack_head >= 0.35 and slack_nut >= 0.35
    ok &= good
    print(f"  {'✓' if good else '✗'} 允许 PCB 孔位偏差 ±{slack_pass:.2f} mm"
          f"（要求 ≥ 0.35）", flush=True)

    # ---- 板底焊点净空自检 ------------------------------------------------
    log("\n========== 板底焊点净空自检 ==========")
    below = [(bb, s) for bb, s in m.below_board]
    for name, probe in support_probes_local(L):
        pb = probe.bounding_box()
        v = 0.0
        for bb, s in below:
            if (bb[0] <= pb.max.X and pb.min.X <= bb[3]
                    and bb[1] <= pb.max.Y and pb.min.Y <= bb[4]):
                inter = probe & s
                if inter is not None:
                    v += sum(t.volume for t in inter.solids())
        good = v < 0.01
        ok &= good
        print(f"  {'✓' if good else '✗'} {name:16s} X {pb.min.X:6.2f}…"
              f"{pb.max.X:6.2f}  Y {pb.min.Y:6.2f}…{pb.max.Y:6.2f}  "
              f"膨胀 {SOLDER_CLEAR:.1f} 后余料 {v:6.3f} mm³", flush=True)

    # ---- 电池仓位自检 ----------------------------------------------------
    log("\n========== 18650 电池仓位自检 ==========")
    batt = battery_envelope(L)
    bbb = batt.bounding_box()
    v_base = (batt & base).volume
    back = Pos(-L.dx, -L.dy, -L.dz)
    batt_local = back * batt
    v_pcb = 0.0
    for bb, s in m.below_board:
        inter = batt_local & s
        if inter is not None:
            v_pcb += sum(x.volume for x in inter.solids())
    good = v_base < 0.01 and v_pcb < 0.01
    ok &= good
    print(f"  {'✓' if good else '✗'} 电池包络 Ø{BATT_D:.1f}×{BATT_L:.0f}  "
          f"X {bbb.min.X:.2f}…{bbb.max.X:.2f}  Y {bbb.min.Y:.2f}…{bbb.max.Y:.2f}  "
          f"Z {bbb.min.Z:.2f}…{bbb.max.Z:.2f}", flush=True)
    print(f"     壳体余料 {v_base:.3f} mm³   板下焊脚余料 {v_pcb:.3f} mm³"
          f"（电池顶面到键轴焊脚 "
          f"{Z_PCB_BOT + m.keys[0]['pin_below'] - bbb.max.Z:.2f} mm）", flush=True)

    # ---- 喇叭装配自检 ----------------------------------------------------
    log("\n========== 腔体喇叭装配自检（C49247001 · 30×7.3×20 朝前 -Y）==========")
    spk = speaker_envelope(L)
    sb = spk.bounding_box()
    v_base = (spk & base).volume
    v_lid = (spk & lid).volume
    # 出音栅开口率：按喇叭正面内开口（本体 30×20 各边再扣 3 mm 边框）算
    inner = (SPK_TX - 6.0) * (SPK_TZ - 6.0)
    ratio = GR_N * GR_W * GR_H / inner
    good = v_base < 0.01 and v_lid < 0.01 and ratio >= 0.45
    ok &= good
    print(f"  {'✓' if good else '✗'} 喇叭包络 {SPK_TX:.0f}×{SPK_TY:.1f}×{SPK_TZ:.0f}"
          f"  X {sb.min.X:.2f}…{sb.max.X:.2f}  Y {sb.min.Y:.2f}…{sb.max.Y:.2f}"
          f"  Z {sb.min.Z:.2f}…{sb.max.Z:.2f}", flush=True)
    print(f"     壳体余料 {v_base:.3f} mm³   顶盖余料 {v_lid:.3f} mm³   "
          f"出音栅开口率 {ratio * 100:.0f}%（{GR_N} 槽 × {GR_W}×{GR_H}）", flush=True)

    # 喇叭包络 + SOLDER_CLEAR 不能再碰任何板下插件焊脚（上下焊盘都要算）
    spk_local = Pos(-L.dx, -L.dy, -L.dz) * plate(
        L.spk_x0 - SOLDER_CLEAR, L.spk_y0 - SOLDER_CLEAR,
        L.spk_x1 + SOLDER_CLEAR, L.spk_y1 + SOLDER_CLEAR,
        L.spk_z0 - L.dz, 0.0, r=0)
    v_pcb = 0.0
    for bb, s in m.below_board:
        inter = spk_local & s
        if inter is not None:
            v_pcb += sum(x.volume for x in inter.solids())
    good = v_pcb < 0.01
    ok &= good
    print(f"  {'✓' if good else '✗'} 喇叭上方（含 {SOLDER_CLEAR:.1f} 焊包余量）"
          f"板下插件余料 {v_pcb:.3f} mm³；喇叭顶面到板底 "
          f"{Z_PCB_BOT - sb.max.Z:.2f} mm", flush=True)

    # 出音栅必须完全落在喇叭 30×20 正面内（泡棉垫压得到一圈完整平面）
    gr_xc = (L.spk_x0 + L.spk_x1) / 2
    gr_zc = (L.spk_z0 + L.spk_z1) / 2
    rim_x = (SPK_TX - ((GR_N - 1) * GR_PITCH + GR_W)) / 2
    rim_z = (SPK_TZ - GR_H) / 2
    good = rim_x >= 2.0 and rim_z >= 1.5
    ok &= good
    print(f"  {'✓' if good else '✗'} 出音栅外沿到喇叭边：X {rim_x:.2f}  Z {rim_z:.2f}"
          f" mm（泡棉垫可压宽度；栅中心 X {gr_xc:.1f} / Z {gr_zc:.1f}）", flush=True)

    # 喇叭正面到前壁：留 SPK_FOAM，装配时用 EVA 泡棉压紧密封
    print(f"     正面到前壁 {L.spk_y0 - WALL:.2f} mm（夹 {SPK_FOAM:.1f} EVA）；"
          f"定位筋单边间隙 {SPK_GAP:.2f} mm，筋高 {CRADLE_H:.1f}", flush=True)

    # ---- 顶盖开口 / 导声管自检 ------------------------------------------
    log("\n========== 顶盖开口 / 麦克风导声管自检 ==========")
    kc = sorted(k["center"][0] for k in m.keys)
    gap_win = (L.X(kc[1]) - KEY_WIN / 2) - (L.X(kc[0]) + KEY_WIN / 2)
    good = KEY_WIN >= 18.2 and gap_win >= 0.5
    ok &= good
    print(f"  {'✓' if good else '✗'} 键窗 {KEY_WIN:.1f} ≥ 18.2（1u 键帽）  "
          f"两窗之间窄条 {gap_win:.2f}（≥0.5，加厚成 {LID_WEB_H:.1f} 竖筋）",
          flush=True)
    print(f"     顶板加强肋：键间竖筋 {gap_win:.2f}×{LID_WEB_H:.1f} + "
          f"{len(LID_RIB_X)} 条 {LID_RIB_T:.1f}×{LID_RIB_H:.1f} 沿 Y 通肋"
          f"（X {LID_RIB_X[0]:.0f} / {LID_RIB_X[1]:.0f}）",
          flush=True)
    for i, mic in enumerate(m.mics, 1):
        x, y = L.XY(*mic["port"])
        tube_bot = L.Z(mic["top"]) + MIC_TUBE_GAP
        # 导声管在 PCB 局部坐标里做探针（PCBl 实体本身就是局部坐标）
        tube_local = cyl(mic["port"][0], mic["port"][1],
                         mic["top"] + MIC_TUBE_GAP - 6.0,
                         mic["top"] + MIC_TUBE_GAP, MIC_TUBE_D / 2)
        v_pcb = 0.0
        for bb, s in m.below_board:
            inter = tube_local & s
            if inter is not None:
                v_pcb += sum(t.volume for t in inter.solids())
        good = v_pcb < 0.01 and v_base >= 0.0
        ok &= good
        print(f"  {'✓' if good else '✗'} 麦 #{i} 声孔 ({x:6.2f},{y:6.2f})  "
              f"导声管 Ø{MIC_TUBE_D:.1f}/Ø{MIC_TUBE_BORE:.1f} "
              f"下端 z={tube_bot:.2f}（麦顶 {L.Z(mic['top']):.2f}+"
              f"{MIC_TUBE_GAP:.1f}）", flush=True)
    lx, ly = L.XY(*m.led["center"])
    v_led = (cyl(lx, ly, L.Z(m.led["lens_top"]) - 0.2, L.Z(m.led["lens_top"]) + 2.0,
                 LED_PORT_D0 / 2) & lid).volume
    good = v_led < 0.01
    ok &= good
    print(f"  {'✓' if good else '✗'} 状态灯导光孔 Ø{LED_PORT_D0:.1f}→"
          f"Ø{LED_PORT_D1:.1f}→Ø{LED_EXIT_D:.1f} @({lx:.2f},{ly:.2f})  "
          f"灯珠上方余料 {v_led:.3f} mm³", flush=True)

    # 充电指示灯（LED1）：光路必须从灯顶一直通到边框顶
    gx, gy = L.XY(*m.chgled["center"])
    v_chg = (cyl(gx, gy, L.Z(m.chgled["top"]) - 0.2, Z_TOP + 0.5,
                 CHG_EXIT_D / 2 - 0.05) & lid).volume
    v_chg0 = (cyl(gx, gy, Z_LID_BOT - 0.1, Z_LID_BOT + CHG_PORT_T0,
                  CHG_PORT_D0 / 2 - 0.05) & lid).volume
    # 集光口也不能切到内壁/边框（LED 离 +Y 内壁只有 3.3）
    to_wall = (L.out_d - WALL) - (gy + CHG_PORT_D0 / 2)
    good = v_chg < 0.01 and v_chg0 < 0.01 and to_wall > 0
    ok &= good
    print(f"  {'✓' if good else '✗'} 充电灯导光孔 Ø{CHG_PORT_D0:.1f}→"
          f"Ø{CHG_EXIT_D:.1f} @({gx:.2f},{gy:.2f})  余料 {v_chg:.3f}/"
          f"{v_chg0:.3f} mm³  集光口到内壁 {to_wall:.2f} mm", flush=True)

    # ---- 拨动开关窗口自检 ------------------------------------------------
    log("\n========== 拨动开关窗口自检 ==========")
    lv, sw = m.switch["lever"], m.switch["body"]
    sx0l, sx1l = sw_slot_x(L)
    c_sw = (sw[0] + sw[3]) / 2
    for tag, d in (("STEP 位置", 0.0),
                   ("反向极限", -SW_TRAVEL if (lv[0] + lv[3]) / 2 >= c_sw
                    else SW_TRAVEL)):
        knob = plate(L.X(lv[0] + d), L.Y(lv[1]), L.X(lv[3] + d), L.out_d + 2.0,
                     L.Z(lv[2]), L.Z(lv[5]))
        v = (knob & base).volume
        good = v < 0.01
        ok &= good
        print(f"  {'✓' if good else '✗'} 拨柄 {tag:9s} X {L.X(lv[0] + d):6.2f}…"
              f"{L.X(lv[3] + d):6.2f}  余料 {v:6.3f} mm³", flush=True)
    good = (sx0l <= lv[0] and lv[3] <= sx1l
            and abs((sx0l + sx1l) / 2 - c_sw) < 1e-6)
    ok &= good
    print(f"  {'✓' if good else '✗'} 窗口 X {L.X(sx0l):6.2f}…{L.X(sx1l):6.2f} "
          f"（宽 {sx1l - sx0l:5.2f}，中心 = 开关电气中心 {L.X(c_sw):6.2f}）",
          flush=True)

    # ---- Type-C 座体偏移自检：PCB 被拽到极限时座体不能顶壁 ---------------
    ub = m.usb["bbox"]
    worst = 0.0
    for sh in (-0.65, 0.65):
        body = plate(L.X(ub[0]) + sh, L.Y(ub[1]), L.X(ub[3]) + sh, L.Y(ub[4]),
                     L.Z(ub[2]), L.Z(ub[5]))
        worst = max(worst, (body & base).volume)
    good = worst < 0.01
    ok &= good
    print(f"  {'✓' if good else '✗'} USB-C 座体 ±0.65 偏移余料 {worst:6.3f} mm³"
          f"（内侧让位台阶 {USB_RELIEF_T} 深）", flush=True)

    # ---- Type-C 插头通路自检 ---------------------------------------------
    cv = m.usb["cavity"]
    plug_w, plug_h = 8.25, 2.4
    yc, zc = L.Y((cv[1] + cv[4]) / 2), L.Z((cv[2] + cv[5]) / 2)
    plug = plate(-3.0, yc - plug_w / 2, L.X(cv[0] + 0.2), yc + plug_w / 2,
                 zc - plug_h / 2, zc + plug_h / 2)
    v = (plug & base).volume
    good = v < 0.01
    ok &= good
    print(f"\n  {'✓' if good else '✗'} Type-C 插头通路  余料 {v:6.3f} mm³   "
          f"单边余量 Y {(cv[4] - cv[1] + 2 * USB_WIN_PAD - plug_w) / 2:.2f} / "
          f"Z {(cv[5] - cv[2] + 2 * USB_WIN_PAD - plug_h) / 2:.2f} mm", flush=True)

    # ---- 挂绳孔 / 天线净空 ----------------------------------------------
    hole = Pos(L.out_w - WALL_X, LANYARD_Y, LANYARD_Z) * Rot(0, 90, 0) * \
        Cylinder(LANYARD_D / 2 - 0.1, WALL_X + 1.0,
                 align=(Align.CENTER, Align.CENTER, Align.MIN))
    v = (hole & base).volume
    good = v < 0.01
    ok &= good
    print(f"  {'✓' if good else '✗'} 挂绳孔 Ø{LANYARD_D:.0f} @(Y {LANYARD_Y:.1f},"
          f" Z {LANYARD_Z:.1f}) 余料 {v:.3f} mm³", flush=True)
    ax0, ax1 = m.module["antenna_y"]
    ax0x, ax1x = m.module["bbox"][0], m.module["bbox"][3]
    print(f"     天线净空段（模组局部 X {ax0x:.1f}–{ax1x:.1f}, Y {ax0:.1f}–{ax1:.1f}）"
          f"投影下方不能有金属件：喇叭局部 X {L.spk_x0 - L.dx:.1f}–"
          f"{L.spk_x1 - L.dx:.1f}，电池局部 Y {bbb.min.Y - L.dy:.1f}–"
          f"{bbb.max.Y - L.dy:.1f}", flush=True)
    ant = plate(L.X(ax0x), L.Y(ax0), L.X(ax1x), L.Y(ax1), 0.0, Z_PCB_BOT, r=0)
    v_ant = (ant & spk).volume + (ant & batt).volume
    good = v_ant < 0.01
    ok &= good
    print(f"  {'✓' if good else '✗'} 天线净空段被喇叭/电池侵入 {v_ant:.3f} mm³",
          flush=True)

    # 壁厚自检：用射线法复现在线平台的「薄壁」判定（< 0.5 mm）
    import thickness_check as tc
    log("\n========== 壁厚自检（< 0.5 mm = 薄壁）==========")
    for name in ("Base", "Lid"):
        r = tc.analyze_stl(OUT / f"{name}.stl", min_t=0.5)
        good = r["area_below"] < 0.5
        ok &= good
        print(f"  {'✓' if good else '✗'} {name:4s} 最小壁厚 {r['min_wall']:6.3f} mm  "
              f"薄壁面积 {r['area_below']:6.2f} mm²", flush=True)
        for c in r["clusters"][:4]:
            if c["area"] >= 0.3:
                print(f"      ⚠ {c['area']:6.2f} mm² 厚 {c['t_min']}–{c['t_max']}  "
                      f"X {c['bbox'][0][0]}…{c['bbox'][1][0]}  "
                      f"Y {c['bbox'][0][1]}…{c['bbox'][1][1]}  "
                      f"Z {c['bbox'][0][2]}…{c['bbox'][1][2]}", flush=True)

    # ---- 拓扑自检 --------------------------------------------------------
    log("\n========== 拓扑自检 ==========")
    for name, part in (("Base", base), ("Lid", lid)):
        tiny = [e for e in part.edges() if e.length < 0.02]
        flat = [f for f in part.faces() if f.area < 1e-4]
        good = (not tiny and not flat and len(part.solids()) == 1
                and part.is_valid)
        ok &= good
        print(f"  {'✓' if good else '✗'} {name:4s} 面 {len(part.faces()):4d}  "
              f"边 {len(part.edges()):4d}  最短边 "
              f"{min(e.length for e in part.edges()):8.4f} mm  "
              f"退化边 {len(tiny):2d}  零面积面 {len(flat)}  BRep有效 {part.is_valid}",
              flush=True)
        for e in tiny[:5]:
            c = e.center()
            print(f"      ⚠ 退化边 len={e.length:.5f} @ ({c.X:.2f},{c.Y:.2f},{c.Z:.2f})")

    log(f"\n  Base 体积 {base.volume:9.1f} mm³")
    print(f"  Lid  体积 {lid.volume:9.1f} mm³")
    print(f"  外壳外形 {L.out_w:.3f} × {L.out_d:.3f} × {Z_RIM_TOP:.2f} mm"
          f"（含面板边框；不含边框 {Z_TOP:.2f}）")
    print(f"  内腔 {L.cav[2] - L.cav[0]:.3f} × {L.cav[3] - L.cav[1]:.3f} mm"
          f" R{L.cav_r:.3f}；板下净高 {Z_UNDER:.1f}")
    print(f"  喇叭（朝前 -Y）X {L.spk_x0:.1f}–{L.spk_x1:.1f}"
          f"  Y {L.spk_y0:.1f}–{L.spk_y1:.1f}  Z {L.spk_z0:.1f}–{L.spk_z1:.1f}")
    print(f"  电池仓 X {L.bay_x0:.1f}–{L.bay_x1:.1f}  Y {L.bay_y0:.1f}–{L.bay_y1:.1f}")
    print(f"  亚克力面板 {panel.bounding_box().size.X:.2f} × "
          f"{panel.bounding_box().size.Y:.2f} × {PANEL_T:.1f}"
          f"（+{PANEL_TAPE:.2f} 背胶），嵌在 {RIM_W:.1f} 宽 × {RIM_H:.1f} 高边框里")
    print(f"  PCB 底面 z={Z_PCB_BOT:.2f}  顶盖底面 z={Z_LID_BOT:.2f}  "
          f"顶面 z={Z_TOP:.2f}")
    print(f"  螺丝 M2.5×{SCREW_LEN} ×4 + 滚花螺母 M2.5×L4.0（Ø3.5）×4")
    log("\n导出:")
    for f in sorted(OUT.iterdir()):
        log(f"  {f.name:20s} {f.stat().st_size / 1024:9.1f} KB")
    log(f"\n总耗时 {time.time() - t0:.1f}s")
    if not ok:
        raise SystemExit("✗ 自检未通过")
    log("✓ 全部自检通过")


if __name__ == "__main__":
    main()
