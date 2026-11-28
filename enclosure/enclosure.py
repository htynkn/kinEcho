"""KinEcho 小伴音盒外壳 — build123d 参数化建模
===============================================
运行::

    uv run enclosure.py        # 建模 + 导出 STEP/STL + 尺寸/干涉/公差自检

外形 **106.0 × 45.2 × 42.9**（长条：2.35 : 1 : 0.95）。上一版是
99.8 × 64.2 × 38.9，深度 64 里有一大半是前脸那条 17 mm 深的喇叭腔；
这一版把喇叭挪到板下，Z 从 38.9 涨到 42.9，Y 从 64.2 收到 45.2。

设计基准（全部来自 PCB 3D 模型的实测值，见 ``pcb_model.py``）：

* 板框 **94.975 × 39.975 × 1.586**，四角 R2.987，4 × Ø2.7 安装孔
* 2 个 MX 轴轴心 (24.765,16.891) / (44.577,16.891)，键体顶面 z=13.04
* 拨动开关在 +Y 边、USB-C 在 -X 边、2 个顶出声 PDM 麦 + WS2812 在 +X 边
* **板下插件（会占底部空间，所有板下特征都按 SOLDER_CLEAR=1.0 让开）**：
  2 个 PH2.0 接线座沉到板下 6.0（X 19.9–25.9/Y 34.9–39.5 与
  X 49.2–53.8/Y 0.05–6.05）；拨动开关本体 12.9×5.6 伸到板下 1.9；
  2 个 MX 键体 14×15.6 伸到板下 1.3；USB-C 壳体脚/焊包在 -X 端

两件式结构（无亚克力面板，纯打印）：

* **Base**（底座）= 底板 + 四壁 + **板下喇叭仓**（C49247001 /
  3020BOX-8Ω2W-2P1.25，本体 20×30×7.3 **平躺**在 -X 端、Type-C 正下方，
  正面朝下，底板开 4 条竖栅）+ **板下 18650 电池仓**（喇叭右侧，长轴沿 X，
  焊线固定）+ 4 个 Ø8 螺丝凸台（焊花螺母在顶盖里，螺丝从底面进，
  **与 AgentDock 完全同一套**：Ø6 沉孔 → 45° 导向锥 → Ø3.8 过孔，
  因为板底离地 27.4，用 M2.5×30）+ 侧壁开口（USB-C / 拨柄 / 挂绳孔）+
  4 个 Ø10 脚垫沉孔（**底面出音，必须贴 ≥3 mm 硅胶脚垫把机身抬起来**）
* **Lid**（顶盖）= 2.0 mm 顶板 + 3.0 mm 定位止口 + 4 根立柱（Ø6，胶粘滚花
  螺母）+ 2 个 19×19 键窗（中间保留 0.81 mm 窄条并整体加厚成竖筋）+
  2 根 **麦克风导声管**（Ø4.4/Ø1.6，从顶盖下表面伸到麦的声孔上方）+
  阶梯导光孔

打印方向：Base 底面贴床、Lid 顶面贴床，**两件都不需要支撑**（出音栅是竖直
通槽，桥接宽度只有 2.2）。
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path

from build123d import (
    Align, Box, Circle, Cone, Cylinder, Pos, Rectangle, RectangleRounded,
    Rot, export_step, export_stl, extrude, import_step,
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

# --- 板下喇叭仓（喇叭平躺，朝底面出声）-----------------------------------
# PCB 上只有喇叭接线座（板下 PH2.0），喇叭本体由外壳定位。
# 选定 **C49247001 = XHXDZ 3020BOX-8Ω2W-2P1.25**（腔体喇叭，自带塑料后腔），
# 规格书（2025-06-18 版，Unit:mm ±0.3）：
#   * 本体 20.0±0.2 × 30.0±0.2 × 7.3±0.2（含正面 0.5 凸沿）
#   * 8Ω ±20%，额定 2W / 最大 2.5W，Fo 1.5kHz ±20%，SPL 97±3dB @0.1W/0.1m
#   * 出线 160±10 mm，端子 2P 1.25 间距
# 摆放：**20 沿 X、30 沿 Y、7.3 沿 Z**，正面朝下贴着底板出声。
# 为什么平躺 + 为什么这个朝向：
#   * 竖在前脸要 17 mm 深的前腔 → 整机 Y 从 45 涨到 64；平躺只吃板下 7.3；
#   * 30 那条边不能沿 Y 放：-X 端两颗 Ø8 螺丝柱（中心 Y 5.6 / 39.6）把可用
#     Y 卡在 9.6…35.6（26 < 30）；而且 -X 端还要给螺丝沉孔 Ø6 让位；
#   * 板下净高 25.8（电池 Ø19 决定），喇叭只有 7.3，头顶离板底还有 17.5 ——
#     USB-C 壳体脚、接线座焊包（最低到板下 6.0）一个都碰不到，见自检。
# 注意：3020BOX 自带密封后腔，外壳这边**不需要**再围封闭背腔，喇叭背面
# 留空即可；装配时喇叭背面垫一块 8 mm EVA（顶到板底）把它压在泡棉垫上。
SPK_TX, SPK_TY, SPK_TZ = 20.0, 30.0, 7.3   # 本体 X / Y / Z 尺寸
SPK_X0 = 11.2                 # 喇叭 -X 面（外壳坐标）：-X 螺丝沉孔 Ø6 的
                              # 边缘在 X 8.41，再留 0.5 → 8.9 起定位筋
                              # （2.0 厚）+ 0.3 间隙 → 11.2
SPK_GAP = 0.3                 # 喇叭与定位筋的单边间隙
CRADLE_T = 2.0                # 喇叭定位筋厚
CRADLE_H = 9.4                # 定位筋高：喇叭 7.3 + 0.7 让位 + 1.4 挡边
SPK_FOAM = 1.0                # 喇叭正面与底板之间 EVA 泡棉垫（压紧后约 0.7）
SPK_Z0 = FLOOR + SPK_FOAM     # 喇叭正面（-Z 面）高度
DIVIDER_T = 2.0               # 喇叭仓 ↔ 电池仓隔板厚（兼电池 -X 挡墙）
DIVIDER_H = 14.0              # 隔板高：必须矮于键体的板下部分（26.09），
                              # 且矮于焊包容忍线（25.49-1.0）
# 底板出音栅：4 条沿 Y 的竖槽，全部落在喇叭正面的内开口（约 14×24）以内，
# 这样槽口外侧仍是一圈完整平面，泡棉垫才能压住密封。
GRL_N, GRL_W, GRL_PITCH, GRL_L = 4, 2.2, 3.6, 22.0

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

# --- 18650 电池仓（板下，喇叭右侧，长轴沿 X）-----------------------------
# -X 侧是喇叭仓隔板（DIVIDER_H），+Y 侧壁顶到 Z_PCB_BOT 兼 PCB 中部支撑，
# -Y 侧壁在键体下面只能做矮（BAY_LOW_H），X > 56.4 之后没有键体了再拉满。
BATT_D = 19.0                 # 电池最大外径（Ø18.4 裸芯 + 热缩/保护板）
BATT_L = 69.0                 # 电池最大长度（65 裸芯 + 保护板 + 焊线）
BATT_PAD = 1.0                # 电池两端余量
BAY_WALL = 2.0                # 仓壁厚
BAY_LOW_H = 14.0              # -Y 侧壁（矮）：必须矮于键体的板下部分
BAY_TALL_FROM_X = 56.4        # 从这个 X 起 -Y 侧壁拉满到板底：2 号键体
                              # （外壳 X 39.99–53.99）之外的干净段
BATT_Z0 = 1.8                 # 电池最低点（底板 1.6 + 0.2 泡棉胶）

# --- 紧固系统：与 AgentDock 完全一致的做法 --------------------------------
# M2.5 圆头螺丝从**底面**穿入：Ø6.0 沉孔（2.2 深）→ 45° 导向锥 → Ø3.8 过孔
# → PCB Ø2.7 孔 → 顶盖立柱里胶粘的 Ø3.5 滚花螺母（通孔螺纹）。
# 唯一变的是长度：AgentDock 的 PCB 只离地 5.0，用 M2.5×8；本机 PCB 底面在
# 23.4（下面要放 18650），所以用 **M2.5×30**（尖端 z=32.2，螺母腔顶 32.99）。
SCREW_LEN = 35                # M2.5 × 35 圆头：板底在 27.4，比上一版高 4 mm，
                              # M2.5×30 的尖端到 32.2，够不到螺母底面 34.2
SCREW_D = 2.5                 # 螺杆公称直径（只用于公差链自检）
SCREW_PASS_D = 3.8            # 凸台过孔：给 PCB 孔位偏差留 ±0.65
HEAD_D, HEAD_T = 6.0, 2.2     # 螺丝头沉孔（从底面进）
HEAD_CONE_H = 1.3             # 沉孔底 → 过孔的 45° 导向锥
POST_D = 8.0                  # 底座螺丝凸台直径（Ø6 沉孔外留 1.0 壁）
LID_POST_D = 6.0              # 顶盖立柱直径（不跟着加粗，见 AgentDock 的教训）
GUSSET_W = 2.4                # 凸台 ↔ 内壁 / 隔板的连接筋宽
NUT_OD = 3.5                  # 滚花铜螺母外径（M2.5 × L4.0，通孔）
NUT_D, NUT_L = NUT_OD + 0.3, 4.0   # 螺母孔 Ø3.8（0.15/边胶层）
# 螺母孔深 7.8：螺母被推到腔底天花板，底面在柱脚上方 3.8，M2.5×30 的尖端
# 从下往上穿过后啮合 3.2 mm，尖端离腔底还有 0.79。
NUT_DEPTH = 9.0
NUT_STEP_D, NUT_STEP_T = 4.4, 0.8  # 孔口引导台阶（柱脚处，兼储胶槽）

# --- 顶盖开口 -------------------------------------------------------------
KEY_WIN = 19.0                # 键窗边长（1u 键帽 18.2 + 下沉余量）
KEY_WIN_R = 2.0
LID_WEB_W = 1.0               # 两键窗之间只有 19.806−19.0 = 0.81 的窄条 →
                              # 整条加厚成 3.0 高的竖筋（不缩窄成细肋，避免薄壁）
LID_WEB_H = 3.0
LED_PORT_D0, LED_PORT_T0 = 7.0, 0.4        # 导光孔第 1 级（集光口，顶板底面起）
LED_PORT_D1, LED_PORT_T1 = 5.0, 0.4        # 第 2 级
LED_EXIT_D = 3.4                           # 出光孔
# 麦克风导声管：顶出声 MEMS 麦，声孔在顶面（z=2.496），离顶盖底面 10.4。
# 从顶盖下表面伸一根 Ø4.4/Ø1.6 的管子到声孔上方 0.5（中间夹泡棉环密封），
# 这样麦只“听”顶盖上的 Ø1.6 小孔，不会收到腔体里的喇叭声。
MIC_TUBE_D, MIC_TUBE_BORE = 4.4, 1.6
MIC_TUBE_GAP = 0.5            # 管子下端与麦顶面的间隙（夹泡棉）

# --- 顶盖定位止口 ---------------------------------------------------------
LIP_T, LIP_H, LIP_GAP = 1.2, 3.0, 0.15
LIP_NOTCH = 2.6               # 止口在立柱周围的让位（NOTCH 半径 = 3 + 2.6）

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
# 底面出音 → 必须把机身抬起来，否则放在桌面/床上等于把喇叭捂住。
# 这 4 个沉孔是给 Ø10 硅胶脚垫定位用的，**厚度至少要 3 mm**。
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
        # 内腔就是一整块圆角矩形（没了前脸那条喇叭腔和隔板）
        self.out_d = (y1 - y0) + 2 * (WALL + CLEAR)
        self.cav_y0 = WALL
        self.cav_y1 = self.out_d - WALL

        # 喇叭：平躺在 -X 端板下，Y 居中
        self.spk_x0 = SPK_X0
        self.spk_x1 = SPK_X0 + SPK_TX
        self.spk_yc = self.out_d / 2
        self.spk_y0 = self.spk_yc - SPK_TY / 2
        self.spk_y1 = self.spk_yc + SPK_TY / 2
        self.spk_z0 = SPK_Z0
        self.spk_z1 = SPK_Z0 + SPK_TZ

        # X 向长度 = max(板框那一段, 喇叭 + 隔板 + 电池那一段)
        self.bay_x0 = self.spk_x1 + SPK_GAP + DIVIDER_T
        pcb_chain = (x1 - x0) + 2 * (WALL_X + CLEAR)
        bay_chain = self.bay_x0 + BATT_L + 2 * BATT_PAD + WALL_X
        self.out_w = max(pcb_chain, bay_chain)
        self.bay_x1 = self.out_w - WALL_X
        self.bay_y0 = self.spk_yc - (BATT_D + 0.6) / 2
        self.bay_y1 = self.spk_yc + (BATT_D + 0.6) / 2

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
    sy0, sy1 = L.spk_y0, L.spk_y1
    x0, x1, y0, y1 = L.bay_x0, L.bay_x1, L.bay_y0, L.bay_y1
    low = FLOOR + CRADLE_H
    div = FLOOR + DIVIDER_H
    full = Z_PCB_BOT
    return [
        # 喇叭仓：-X / -Y / +Y 三面定位筋（+X 侧就是隔板）
        ("喇叭筋-X", sx0 - g - t, sy0 - g - t, sx0 - g, sy1 + g + t, low),
        ("喇叭筋-Y", sx0 - g - t, sy0 - g - t, sx1 + g + t, sy0 - g, low),
        ("喇叭筋+Y", sx0 - g - t, sy1 + g, sx1 + g + t, sy1 + g + t, low),
        # 喇叭 ↔ 电池隔板
        ("喇叭电池隔板", sx1 + g, sy0 - g - t, sx1 + g + DIVIDER_T, sy1 + g + t, div),
        # 电池仓 -Y 侧壁：键体下面只做矮，过了 2 号键体再拉满
        ("电池仓-Y壁(矮)", x0, y0 - BAY_WALL, BAY_TALL_FROM_X, y0, low + 0.0),
        ("电池仓-Y壁(高)", BAY_TALL_FROM_X, y0 - BAY_WALL, x1, y0, full),
        # 电池仓 +Y 侧壁：整条拉满
        ("电池仓+Y壁", x0, y1, x1, y1 + BAY_WALL, full),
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

    # 4.3b 走线：不另开缺口。板下所有内部墙最高 15.6（+Y 电池仓壁 27.4 那面
    # 不需要跨线），喇叭/电池的线直接从仓壁上方翻过去接板下的 PH2.0 接线座：
    #   * 喇叭线 → +Y 跨过喇叭筋（11.0）→ 喇叭接线座（X 22.3–28.3 / Y 37.6–42.2）
    #   * 电池线 → -Y 跨过电池仓矮壁（15.6）→ 电池接线座（X 51.6–56.2 / Y 2.7–8.7）
    # 这样仓壁保持完整（不切细缝），也不会有线被顶盖止口压住。

    # 4.4 底板出音栅（4 条沿 Y 的竖槽）：全部落在喇叭正面内开口里，
    # 槽口外侧保留一圈完整平面给 EVA 泡棉垫压紧密封。
    for i in range(GRL_N):
        xc = (L.spk_x0 + SPK_TX / 2) + (i - (GRL_N - 1) / 2) * GRL_PITCH
        base -= plate(xc - GRL_W / 2, L.spk_yc - GRL_L / 2,
                      xc + GRL_W / 2, L.spk_yc + GRL_L / 2,
                      -0.5, FLOOR + 0.5, r=GRL_W / 2 - 0.2)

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

    # 4.6 脚垫定位沉槽（底面出音，靠这 4 个硅胶脚垫把机身抬起来）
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

    # 5.1 顶板 + 一圈定位止口
    lid = plate(0, 0, L.out_w, L.out_d, Z_LID_BOT, Z_TOP, L.out_r)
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
    # 隔板已移到喇叭仓那侧（不高过 DIVIDER_H），止口不需要再断开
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
    return lid


# ===========================================================================
# 6. 装配体辅助（喇叭 / 电池包络，用于干涉与装配自检）
# ===========================================================================
def speaker_envelope(L: Layout):
    """20 × 30 × 7.3 腔体喇叭（C49247001）的包络（外壳坐标）。

    平躺在 -X 端板下，正面（-Z）坐在 SPK_FOAM 厚的泡棉垫上朝底板出声。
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
        log(f"[{time.time() - t0:6.1f}s] build_lid 完成（建模总耗时 {time.time() - t0:.1f}s）")
    return m, L, base, lid


def main():
    t0 = time.time()
    m, L, base, lid = build()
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
    chk("Lid 顶面", bb.max.Z, Z_TOP)
    chk("Lid 实体数", len(lid.solids()), 1)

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
          f"  （止口 0.15 单边间隙、隔板处止口已断开）", flush=True)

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

    # ---- 螺母装配自检 ----------------------------------------------------
    log("\n========== 螺母装配自检 ==========")
    z_seat = L.Z(nut_bottom_local(m)) + NUT_DEPTH    # 腔底天花板
    z_nut_bot = z_seat - NUT_L
    z_tip = HEAD_T + SCREW_LEN                       # 螺丝尖端
    for i, (hx, hy, _) in enumerate(m.mount_holes, 1):
        x, y = L.XY(hx, hy)
        foot = L.Z(contact_z_local(m, hx, hy))
        v = (cyl(x, y, foot - 1.0, z_seat - 0.02, NUT_OD / 2 - 0.05) & lid).volume
        engage = z_tip - z_nut_bot
        good = v < 0.01 and engage >= 2.0 and z_tip <= z_seat - 0.5
        ok &= good
        print(f"  {'✓' if good else '✗'} 螺母 #{i} @({x:6.2f},{y:6.2f})  "
              f"柱脚 z={foot:5.2f}  推入 {z_seat - foot - NUT_L:4.1f} mm  "
              f"余料 {v:6.3f} mm³  啮合 {engage:4.2f} mm", flush=True)
    print(f"     螺母占 z {z_nut_bot:.2f}–{z_seat:.2f}，螺丝尖端 z {z_tip:.2f}"
          f"（尖端留空 {z_seat - z_tip:.2f} mm，不顶底）", flush=True)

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
    log("\n========== 腔体喇叭装配自检（C49247001 · 20×30×7.3 平躺朝下）==========")
    spk = speaker_envelope(L)
    sb = spk.bounding_box()
    v_base = (spk & base).volume
    v_lid = (spk & lid).volume
    # 出音栅开口率：按喇叭正面内开口（本体 30×20 各边再拓 3 mm 边框）算
    inner = (SPK_TX - 6.0) * (SPK_TY - 6.0)
    ratio = GRL_N * GRL_W * GRL_L / inner
    good = v_base < 0.01 and v_lid < 0.01 and ratio >= 0.45
    ok &= good
    print(f"  {'✓' if good else '✗'} 喇叭包络 {SPK_TX:.0f}×{SPK_TY:.0f}×{SPK_TZ:.1f}"
          f"  X {sb.min.X:.2f}…{sb.max.X:.2f}  Y {sb.min.Y:.2f}…{sb.max.Y:.2f}"
          f"  Z {sb.min.Z:.2f}…{sb.max.Z:.2f}", flush=True)
    print(f"     壳体余料 {v_base:.3f} mm³   顶盖余料 {v_lid:.3f} mm³   "
          f"出音栅开口率 {ratio * 100:.0f}%（{GRL_N} 槽 × {GRL_W}×{GRL_L}）", flush=True)

    # 喇叭包络 + SOLDER_CLEAR 不能再碰任何板下插件焊脚（用户要求：上下焊盘都要算）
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

    # 喇叭正面内开口必须完全包住出音栅（否则泡棉垫压不到完整平面）
    gx0 = L.spk_x0 + SPK_TX / 2 - ((GRL_N - 1) / 2 * GRL_PITCH + GRL_W / 2)
    gx1 = L.spk_x0 + SPK_TX / 2 + ((GRL_N - 1) / 2 * GRL_PITCH + GRL_W / 2)
    rim_x = min(gx0 - L.spk_x0, L.spk_x1 - gx1)
    rim_y = ((SPK_TY - GRL_L) / 2)
    good = rim_x >= 2.0 and rim_y >= 2.0
    ok &= good
    print(f"  {'✓' if good else '✗'} 出音栅外沿到喇叭边：X {rim_x:.2f}  Y {rim_y:.2f}"
          f" mm（泡棉垫可压宽度，要求 ≥ 2.0）", flush=True)

    # 装配间隙：喇叭四周与定位筋、装配后上面还得压一块泡棉
    print(f"     定位筋：单边间隙 {SPK_GAP:.2f} mm，筋高 {CRADLE_H:.1f}；"
          f"背面到板底 {Z_PCB_BOT - sb.max.Z:.2f} mm 夹 8 mm EVA 压紧", flush=True)

    # ---- 顶盖开口 / 导声管自检 ------------------------------------------
    log("\n========== 顶盖开口 / 麦克风导声管自检 ==========")
    kc = sorted(k["center"][0] for k in m.keys)
    gap_win = (L.X(kc[1]) - KEY_WIN / 2) - (L.X(kc[0]) + KEY_WIN / 2)
    good = KEY_WIN >= 18.2 and gap_win >= 0.5
    ok &= good
    print(f"  {'✓' if good else '✗'} 键窗 {KEY_WIN:.1f} ≥ 18.2（1u 键帽）  "
          f"两窗之间窄条 {gap_win:.2f}（≥0.5，加厚成 {LID_WEB_H:.1f} 竖筋）",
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
    print(f"  {'✓' if good else '✗'} 导光孔 Ø{LED_PORT_D0:.1f}→Ø{LED_PORT_D1:.1f}"
          f"→Ø{LED_EXIT_D:.1f} @({lx:.2f},{ly:.2f})  灯珠上方余料 {v_led:.3f} mm³",
          flush=True)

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
    print(f"  外壳外形 {L.out_w:.3f} × {L.out_d:.3f} × {Z_TOP:.2f} mm")
    print(f"  内腔 {L.cav[2] - L.cav[0]:.3f} × {L.cav[3] - L.cav[1]:.3f} mm"
          f" R{L.cav_r:.3f}；板下净高 {Z_UNDER:.1f}")
    print(f"  喇叭（平躺朝下）X {L.spk_x0:.1f}–{L.spk_x1:.1f}"
          f"  Y {L.spk_y0:.1f}–{L.spk_y1:.1f}  Z {L.spk_z0:.1f}–{L.spk_z1:.1f}")
    print(f"  电池仓 X {L.bay_x0:.1f}–{L.bay_x1:.1f}  Y {L.bay_y0:.1f}–{L.bay_y1:.1f}")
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
