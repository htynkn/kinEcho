"""KinEcho 小伴音盒外壳 — build123d 参数化建模
===============================================
运行::

    uv run enclosure.py        # 建模 + 导出 STEP/STL + 尺寸/干涉/公差自检

设计基准（全部来自 PCB 3D 模型的实测值，见 ``pcb_model.py``）：

* 板框 **94.975 × 39.975 × 1.586**，四角 R2.987，4 × Ø2.7 安装孔
* 2 个 MX 轴轴心 (24.765,16.891) / (44.577,16.891)，键体顶面 z=13.04
* 拨动开关在 +Y 边、USB-C 在 -X 边、2 个顶出声 PDM 麦 + WS2812 在 +X 边
* 板下 2 个 PH2.0 接线座（喇叭 / 电池）沉到板下 6.0

两件式结构（无亚克力面板，纯打印）：

* **Base**（底座）= 底板 + 四壁 + **前部喇叭独立腔**（C49247001 /
  3020BOX-8Ω2W-2P1.25，本体 20×30×7.3，向前出声，前壁开竖栅）+
  中间 **18650 电池仓**（PCB 下方，焊线固定）+ 4 个 Ø8
  螺丝凸台 + 电池仓壁兼 PCB 支撑 + 侧壁开口（USB-C / 拨柄 / 挂绳孔）
  螺丝孔从底面进入：Ø6.0 沉孔 → 45° 导向锥 → Ø3.8 过孔（**与 AgentDock
  完全同一套处理**，只是底座高了 ~23 mm，所以螺丝从 M2.5×8 换成 M2.5×30）
* **Lid**（顶盖）= 2.0 mm 顶板 + 3.0 mm 定位止口 + 4 根立柱（Ø6，胶粘滚花
  螺母）+ 2 个 19×19 键窗（中间保留 0.81 mm 窄条并整体加厚成竖筋）+
  2 根 **麦克风导声管**（Ø4.4/Ø1.6，从顶盖下表面伸到麦的声孔上方）+
  阶梯导光孔

打印方向：Base 底面贴床、Lid 顶面贴床，**两件都不需要支撑**。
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

# --- 前部喇叭腔 -----------------------------------------------------------
# PCB 上只有喇叭接线座（板下 PH2.0 焊盘），喇叭本体要由外壳给位置。
# 选定 **C49247001 = XHXDZ 3020BOX-8Ω2W-2P1.25**（腔体喇叭，托盘装），
# 规格书（2025-06-18 版，Unit:mm ±0.3）实测外形：
#   * 本体 20.0±0.2（宽）× 30.0±0.2（长，含出线凸台）× 7.3±0.2（厚，
#     含正面 0.5 凸沿；纯本体 6.8）
#   * 8Ω ±20%，额定 2W / 最大 2.5W，Fo 1.5kHz ±20%，SPL 97±3dB @0.1W/0.1m
#   * 出线 160±10 mm，端子 2P 1.25 间距
# **向前（-Y）出声**，30 那条边沿 X、20 那条边沿 Z：
#   * 顶面已经被 2 个 19×19 键窗 + 2 个麦孔 + 导光孔占满，塞不下大喇叭；
#   * 喇叭放前面后离 2 个麦（+X 边）最远，不会啸叫；
#   * 前面单独一段腔体把电池/主板隔开，也顺手做成加强隔板。
# 喇叭变薄（12 → 7.3）后背面空腔从 4.0 涨到 8.7 mm，等于给这颗 2W 喇叭
# 白送一段背腔，低频比原 40×20×12 方案更好；前腔深度 17 保持不变。
SPK_CHAMBER = 17.0            # 前腔净深（前壁内表面 → 隔板前表面）
DIVIDER_T = 2.0               # 喇叭腔与电池/主板腔之间的隔板厚
# 腔体喇叭本体（宽 X × 高 Z × 厚 Y），取规格书上限值以便包络留有余量
SPK_W, SPK_H, SPK_D = 30.0, 20.0, 7.3
SPK_GAP = 0.4                 # 喇叭与侧向定位筋的单边间隙
SPK_WALL = 2.4                # 喇叭定位筋厚
SPK_SHELF_T = 2.0             # 喇叭托板厚
SPK_GASKET = 1.0              # 喇叭正面与内壁之间 EVA 泡棉垫（装配时贴）
SPK_Z = 9.5                   # 喇叭底面高度（外壳坐标）
SPK_XC = 40.0                 # 喇叭中心 X（外壳坐标）：**故意偏左**。
                              # BK7258_L 的天线净空段在模组 -Y 端（PCB 局部
                              # X 59.6–77.6 → 外壳 62.2–80.2），天线正朝前辐射；
                              # 喇叭磁钢放在 X 25–55，离开天线 7 mm 以上。
GR_W, GR_PITCH = 2.6, 3.8     # 前壁出音栅：竖槽宽 / 节距
GR_H = 16.5                   # 竖槽高（≤ 喇叭 20 高，上下各留 1.75 边框）
GR_N = 8                      # 竖槽数（7 × 3.8 + 2.6 = 29.2，落在 30 mm 宽喇叭内）

# --- Z 向尺寸链 -----------------------------------------------------------
# 底座要同时装下：18650（Ø18.4，带保护板/热缩后按 Ø19 算）+ PCB 板下焊脚。
# 实测：键轴焊脚最低点 −1.914（板下），电池顶面必须让开 0.8 以上的锡包余量。
Z_PCB_BOT = 23.4              # PCB 底面高度（= 凸台/电池仓壁/筋顶面）
Z_KEYS_CLEAR = 0.46           # 键体顶面与顶盖底面的间隙（照 AgentDock）
Z_LID_BOT = Z_PCB_BOT + 13.5  # 顶盖底面 = 底座壁顶 = 36.90
LID_T = 2.0                   # 顶板厚
Z_TOP = Z_LID_BOT + LID_T     # 顶板上表面 = 38.90

# --- 18650 电池仓（PCB 正下方，长轴沿 X）---------------------------------
# 电池仓四周壁顶到 Z_PCB_BOT：既是仓壁又是 PCB 的中间支撑（4 个角凸台 +
# 3 面仓壁 + 后仓壁 = PCB 一共 7 处承接，按键 45 g 压力下 PCB 不会下弯）。
BATT_D = 19.0                 # 电池最大外径（Ø18.4 裸芯 + 热缩/保护板）
BATT_L = 69.0                 # 电池最大长度（65 裸芯 + 保护板 + 焊线）
BAY_Y0, BAY_Y1 = 10.8, 30.4   # 仓内 Y 范围（19.6 → 电池单边 0.3 余量）
BAY_X0, BAY_X1 = 10.0, 81.5   # 仓内 X 范围（71.5 → 电池两端各 1.25 余量）
BAY_WALL = 2.0                # 仓壁厚
BAY_LOW_H = 14.0              # 前侧仓壁（−Y 那面）高度：必须矮于键体的板下
                              # 部分（-1.31 → 22.09），否则键体会压在仓壁上
BATT_Z0 = 1.8                 # 电池最低点（底板 1.6 + 0.2 泡棉胶）
BATT_WIRE_NOTCH_W, BATT_WIRE_NOTCH_H = 8.0, 6.0   # 仓壁顶部的走线缺口

# --- 紧固系统：与 AgentDock 完全一致的做法 --------------------------------
# M2.5 圆头螺丝从**底面**穿入：Ø6.0 沉孔（2.2 深）→ 45° 导向锥 → Ø3.8 过孔
# → PCB Ø2.7 孔 → 顶盖立柱里胶粘的 Ø3.5 滚花螺母（通孔螺纹）。
# 唯一变的是长度：AgentDock 的 PCB 只离地 5.0，用 M2.5×8；本机 PCB 底面在
# 23.4（下面要放 18650），所以用 **M2.5×30**（尖端 z=32.2，螺母腔顶 32.99）。
SCREW_LEN = 30                # M2.5 × 30 圆头（M2.5×25 够不到螺母）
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
NUT_DEPTH = 7.8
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
PAD_D, PAD_T = 10.0, 0.4      # 底部防滑垫沉槽（Ø10 × 0.4，贴硅胶垫）
                              # 只做 0.4（2 层）深：再深就是一整块 14 mm
                              # 的悬空顶盖，打印会塌；0.4 的沉槽几乎看不出来
PAD_POS = ((13.0, 8.0), (88.0, 8.0), (13.0, 50.0), (88.0, 50.0))  # 外壳坐标
LANYARD_D = 5.0               # 挂绳孔（+X 侧壁，Ø5，四周全在实体壁里）
LANYARD_Y, LANYARD_Z = 26.0, 31.0   # 外壳坐标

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
        self.out_w = (x1 - x0) + 2 * (WALL_X + CLEAR)
        # 前部喇叭腔 + 隔板 + PCB 腔 + 后壁
        self.front_in = WALL                                  # 前壁内表面
        self.div0 = self.front_in + SPK_CHAMBER                # 隔板前表面 = 18.60
        self.div1 = self.div0 + DIVIDER_T                      # 隔板后表面 = 20.60
        self.cav_y0 = self.div1                                # PCB 腔前边界
        self.cav_y1 = self.cav_y0 + (y1 - y0) + 2 * CLEAR      # PCB 腔后边界
        self.out_d = self.cav_y1 + WALL
        self.dy = self.cav_y0 + CLEAR - y0     # PCB 局部 Y → 外壳 Y
        self.div0_local = self.div0 - self.dy   # 隔板前表面（PCB 局部）
        self.div1_local = self.div1 - self.dy   # 隔板后表面（PCB 局部）
        self.cav_r = self.m.corner_radius + CLEAR
        self.out_r = self.cav_r + WALL
        self.z_pcb1 = self.dz + self.m.thickness

    def X(self, x):  return x + self.dx
    def Y(self, y):  return y + self.dy
    def Z(self, z):  return z + self.dz
    def XY(self, x, y): return (x + self.dx, y + self.dy)

    @property
    def cav(self):
        """PCB 腔（外壳坐标）。"""
        return (WALL_X, self.div1, self.out_w - WALL_X, self.out_d - WALL)

    @property
    def cav_all(self):
        """整个内腔（含前部喇叭腔，外壳坐标）——顶盖止口按它走。"""
        return (WALL_X, WALL, self.out_w - WALL_X, self.out_d - WALL)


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


def gusset_rects_local(L: "Layout"):
    """每个螺丝凸台朝最近内腔壁和隔板/后壁各一条连接筋（PCB 局部坐标）。

    凸台中心到内腔壁只有 4.0（= CLEAR 1.0 + 孔距板边 3.0），Ø8 凸台刚好与
    内腔壁相切。纯相切在布尔运算里会留零厚度接缝，所以**显式加一条 2.4 宽、
    伸进壁里 1.0 的连接筋**，既消掉相切、又给螺丝柱加侧向刚度。
    """
    m = L.m
    out = []
    for hx, hy, _ in m.mount_holes:
        # X 方向：朝更近的端壁
        if hx < 47.5:
            out.append((f"筋@{hx:.0f},{hy:.0f}→-X壁",
                        hx - POST_D / 2 - 1.0, hy - GUSSET_W / 2, hx, hy + GUSSET_W / 2))
        else:
            out.append((f"筋@{hx:.0f},{hy:.0f}→+X壁",
                        hx, hy - GUSSET_W / 2, hx + POST_D / 2 + 1.0, hy + GUSSET_W / 2))
        # Y 方向：前排朝隔板，后排朝 +Y 壁
        if hy < 20.0:
            out.append((f"筋@{hx:.0f},{hy:.0f}→隔板",
                        hx - GUSSET_W / 2, L.div0_local + 0.5,
                        hx + GUSSET_W / 2, hy))
        else:
            out.append((f"筋@{hx:.0f},{hy:.0f}→+Y壁",
                        hx - GUSSET_W / 2, hy, hx + GUSSET_W / 2,
                        hy + POST_D / 2 + 1.0))
    return out


def bay_wall_rects_local(L: "Layout"):
    """电池仓三面「高壁」（顶到 PCB 底面）的矩形（PCB 局部坐标）。"""
    return [
        ("电池仓左壁", BAY_X0 - BAY_WALL, BAY_Y0 - BAY_WALL,
         BAY_X0, BAY_Y1 + BAY_WALL),
        ("电池仓右壁", BAY_X1, BAY_Y0 - BAY_WALL,
         BAY_X1 + BAY_WALL, BAY_Y1 + BAY_WALL),
        ("电池仓后壁", BAY_X0, BAY_Y1, BAY_X1, BAY_Y1 + BAY_WALL),
    ]


def support_probes_local(L: "Layout"):
    """所有顶到 PCB 底面的底座特征，按 SOLDER_CLEAR 扩大后做成探针（局部坐标）。

    与 build_base 里加料同源（同一批参数），所以自检不会和实际几何脱节。
    """
    m = L.m
    z0 = m.below_board_min_z - 0.5
    probes = [(f"螺丝凸台{i}", cyl(hx, hy, z0, 0.0, POST_D / 2 + SOLDER_CLEAR))
              for i, (hx, hy, _) in enumerate(m.mount_holes, 1)]
    for name, x0, y0, x1, y1 in bay_wall_rects_local(L) + gusset_rects_local(L):
        probes.append((name, plate(x0 - SOLDER_CLEAR, y0 - SOLDER_CLEAR,
                                   x1 + SOLDER_CLEAR, y1 + SOLDER_CLEAR, z0, 0.0)))
    return probes


# ===========================================================================
# 4. 底座
# ===========================================================================
def build_base(L: Layout):
    m = L.m
    cx0, cy0, cx1, cy1 = L.cav

    # 4.1 外形 + 内腔（内腔 = 一整块圆角矩形，再把隔板加回去）
    ax0, ay0, ax1, ay1 = L.cav_all
    base = plate(0, 0, L.out_w, L.out_d, 0, Z_LID_BOT, L.out_r)
    base -= plate(ax0, ay0, ax1, ay1, FLOOR, Z_LID_BOT + 1.0, L.cav_r)
    # 隔板（喇叭腔 ↔ 电池/主板腔），顶面留 0.1 与顶盖脱开
    base += plate(WALL_X - 0.5, L.div0, L.out_w - WALL_X + 0.5, L.div1,
                  FLOOR, Z_LID_BOT - 0.1, r=0)

    # 4.2 四角螺丝凸台 + 连接筋
    for hx, hy, _ in m.mount_holes:
        x, y = L.XY(hx, hy)
        base += cyl(x, y, FLOOR, Z_PCB_BOT, POST_D / 2)
    for name, x0g, y0g, x1g, y1g in gusset_rects_local(L):
        base += plate(L.X(x0g), L.Y(y0g), L.X(x1g), L.Y(y1g),
                      FLOOR, Z_PCB_BOT, r=0)

    # 4.2b 螺丝过孔 + 头部沉孔 + 导向锥（必须在加完筋之后切）
    for hx, hy, _ in m.mount_holes:
        x, y = L.XY(hx, hy)
        base -= cyl(x, y, -0.5, Z_PCB_BOT, SCREW_PASS_D / 2)
        base -= cyl(x, y, -0.5, HEAD_T, HEAD_D / 2)
        base -= cone(x, y, HEAD_T, HEAD_T + HEAD_CONE_H,
                     HEAD_D / 2, SCREW_PASS_D / 2)

    # 4.3 18650 电池仓（PCB 正下方）
    base += plate(L.X(BAY_X0 - BAY_WALL), L.Y(BAY_Y0 - BAY_WALL),
                  L.X(BAY_X0), L.Y(BAY_Y1 + BAY_WALL),
                  FLOOR, Z_PCB_BOT, r=0)                       # 左端壁（高）
    base += plate(L.X(BAY_X1), L.Y(BAY_Y0 - BAY_WALL),
                  L.X(BAY_X1 + BAY_WALL), L.Y(BAY_Y1 + BAY_WALL),
                  FLOOR, Z_PCB_BOT, r=0)                       # 右端壁（高）
    base += plate(L.X(BAY_X0), L.Y(BAY_Y1),
                  L.X(BAY_X1), L.Y(BAY_Y1 + BAY_WALL),
                  FLOOR, Z_PCB_BOT, r=0)                       # 后壁（高）
    base += plate(L.X(BAY_X0), L.Y(BAY_Y0 - BAY_WALL),
                  L.X(BAY_X1), L.Y(BAY_Y0),
                  FLOOR, FLOOR + BAY_LOW_H, r=0)               # 前壁（矮）
    # 走线缺口：仓壁顶部，让电池/喇叭的线能进出（焊线固定，无弹簧仓）
    base -= plate(L.X(BAY_X0 - BAY_WALL - 0.5), L.Y(16.0),
                  L.X(BAY_X0 + 0.5), L.Y(16.0 + BATT_WIRE_NOTCH_W),
                  Z_PCB_BOT - BATT_WIRE_NOTCH_H, Z_PCB_BOT + 0.5, r=0)
    base -= plate(L.X(20.0), L.Y(BAY_Y1 - 0.5),
                  L.X(20.0 + BATT_WIRE_NOTCH_W), L.Y(BAY_Y1 + BAY_WALL + 0.5),
                  Z_PCB_BOT - BATT_WIRE_NOTCH_H, Z_PCB_BOT + 0.5, r=0)
    # 喇叭线从隔板下方穿过（两个缺口：左侧走线 + 喇叭座正下方）
    for nx0 in (1.5, 46.0):
        base -= plate(nx0, L.div0 - 0.5, nx0 + 8.0, L.div1 + 0.5,
                      FLOOR - 0.5, FLOOR + 5.5, r=0)

    # 4.4 前部喇叭腔：托板 + 两侧定位筋（顶部开口，喇叭从上往下放）
    sx0 = SPK_XC - SPK_W / 2 - SPK_GAP - SPK_WALL
    sx1 = SPK_XC + SPK_W / 2 + SPK_GAP + SPK_WALL
    spk_x0 = SPK_XC - SPK_W / 2
    # 托板拆成前后两条承托台（整块 30.8 × 17.7 的水平板在 FDM 上会大面积
    # 塌陷；两条 2.6 / 5.4 深的台面跨距小，且喇叭底面本来只需要两端受力）
    base += plate(sx0, WALL - 0.2, sx1, WALL + 2.4,
                  SPK_Z - SPK_SHELF_T, SPK_Z, r=0)             # 前承托台
    base += plate(sx0, L.div0 - 5.4, sx1, L.div0 + 0.5,
                  SPK_Z - SPK_SHELF_T, SPK_Z, r=0)             # 后承托台
    base += plate(sx0, WALL - 0.2, spk_x0, L.div0 + 0.5,
                  SPK_Z - SPK_SHELF_T, SPK_Z + SPK_H + 1.5, r=0)   # 左筋
    base += plate(spk_x0 + SPK_W + 2 * SPK_GAP, WALL - 0.2, sx1, L.div0 + 0.5,
                  SPK_Z - SPK_SHELF_T, SPK_Z + SPK_H + 1.5, r=0)   # 右筋
    # 前壁出音栅（竖槽，FDM 不需要支撑）
    gr_xc = SPK_XC
    for i in range(GR_N):
        xc = gr_xc + (i - (GR_N - 1) / 2) * GR_PITCH
        base -= slot_y(-0.5, WALL + 0.5, xc, SPK_Z + SPK_H / 2,
                       GR_W, GR_H, r=1.0)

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

    # 4.6 底部防滑垫沉槽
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
    # 隔板正好从内腔中间横穿：止口到这里要断开，否则会和底座隔板干涉
    lip -= plate(0.0, L.div0 - 0.2, L.out_w, L.div1 + 0.2,
                 Z_LID_BOT - LIP_H - 0.2, Z_LID_BOT + 0.1, r=0)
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
    """30 × 20 × 7.3 腔体喇叭（C49247001）的包络（外壳坐标，前面留 SPK_GASKET
    泡棉）。"""
    x0 = SPK_XC - SPK_W / 2
    y0 = WALL + SPK_GASKET
    return plate(x0, y0, x0 + SPK_W, y0 + SPK_D, SPK_Z, SPK_Z + SPK_H, r=0)


def battery_envelope(L: Layout):
    """Ø19 × 69 的 18650 包络（含保护板/热缩），沿 X 横卧在电池仓里。"""
    xc = L.X((BAY_X0 + BAY_X1) / 2)
    yc = L.Y((BAY_Y0 + BAY_Y1) / 2)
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
    log("\n========== 腔体喇叭装配自检（C49247001 · 30×20×7.3）==========")
    spk = speaker_envelope(L)
    v_base = (spk & base).volume
    v_lid = (spk & lid).volume
    # 喇叭正面对应的前壁：出音栅开口率
    open_w = GR_N * GR_W
    ratio = open_w * GR_H / (SPK_W * SPK_H)
    good = v_base < 0.01 and v_lid < 0.01 and ratio >= 0.45
    ok &= good
    print(f"  {'✓' if good else '✗'} 喇叭包络 {SPK_W:.0f}×{SPK_H:.0f}×{SPK_D:.1f}"
          f"  X {spk.bounding_box().min.X:.2f}…{spk.bounding_box().max.X:.2f}"
          f"  Z {SPK_Z:.2f}…{SPK_Z + SPK_H:.2f}", flush=True)
    print(f"     壳体余料 {v_base:.3f} mm³   顶盖余料 {v_lid:.3f} mm³   "
          f"出音栅开口率 {ratio * 100:.0f}%（{GR_N} 槽 × {GR_W}×{GR_H}）", flush=True)
    # 喇叭背面必须留泡棉/走线空间
    gap_rear = L.div0 - (WALL + SPK_GASKET + SPK_D)
    good = gap_rear >= 3.0
    ok &= good
    print(f"  {'✓' if good else '✗'} 喇叭背面 → 隔板  {gap_rear:5.2f} mm"
          f"（贴 3 mm 泡棉压紧；要求 ≥ 3.0）", flush=True)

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
    print(f"     天线净空段（模组 Y {ax0:.2f}–{ax1:.2f}）以上无金属件：喇叭在"
          f" X {spk.bounding_box().min.X:.1f}–{spk.bounding_box().max.X:.1f}，"
          f"电池 Y {bbb.min.Y - L.dy:.1f}–{bbb.max.Y - L.dy:.1f}（局部）", flush=True)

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
    print(f"  内腔 PCB 段 {L.cav[2] - L.cav[0]:.3f} × {L.cav[3] - L.cav[1]:.3f} mm"
          f" R{L.cav_r:.3f}；前喇叭腔 {SPK_CHAMBER:.1f} 深")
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
