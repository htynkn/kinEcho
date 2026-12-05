"""KinEcho PCB 3D 模型解析层
==========================
数据来源：嘉立创 EDA 专业版导出的 STEP（``../hardware/3D_PCB1_*.step``）。

本模块**不建模**，只把 STEP 里的几何事实提取成结构化锚点：

* 板框（外形尺寸、板厚、四角圆角）与 4 个 Ø2.7 安装孔
* 2 个 MX 机械轴（轴心 / 键体轮廓 / 轴顶）+ 键体板下高度
* 拨动开关（本体 / 拨柄 / 电气中心）
* USB-C 座与**插头空腔**（面板开口的定位基准）
* 2 个 PDM 硅麦（封装、声孔位置）
* WS2812 指示灯（封装 / 灯珠顶面）
* BK7258_L 模组（包围盒 + 屏蔽罩范围 → 天线净空段）
* 板下 2 个 2P 接线座（喇叭 / 电池）
* 板底最低点、板上高元件清单

``enclosure.py`` 用这些锚点做参数化建模；同时每个锚点都会和下面的 ``EXPECT``
表比对（容差 0.02 mm）。**PCB 一旦改版，这里会第一时间报错**，而不是默默
生成一个装不进去的外壳。

所有坐标都是 **PCB 局部坐标**：Z=0 = PCB 底面，Z=+1.586 = PCB 顶面（元件朝 +Z）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from build123d import GeomType, import_step

HERE = Path(__file__).resolve().parent
HW = HERE.parent / "hardware"


def find_pcb_step() -> Path:
    """取 ``hardware/`` 下最新的 STEP（EasyEDA 每次导出都会带日期后缀）。"""
    cands = sorted(HW.glob("*.step")) + sorted(HW.glob("*.STEP"))
    if not cands:
        raise FileNotFoundError(f"找不到 PCB STEP：{HW}/*.step")
    return max(cands, key=lambda p: p.stat().st_mtime)


# ---------------------------------------------------------------------------
# 期望值（2026-11-22 版 PCB 实测）。任何一项对不上就报错。
#
# 本版 PCB 的关键事实（供改版时对照）：
#   * 板框 94.975 × 39.975 × 1.586，四角 R2.987
#   * 4 × Ø2.7 安装孔 (3,3)/(3,37)/(92,37)/(92,3)：距板边 3.0（比 AgentDock 的
#     1.65 更靠内），Ø8 螺丝凸台刚好与内腔壁相切，Ø6 沉孔不再切进壁里
#   * 2 个 MX 轴轴心 (24.774,16.89) / (44.58,16.89)，间距 19.806（1u 键帽
#     18.2 → 两键之间只剩 0.81 的顶板窄条）
#   * 拨动开关在 +Y 边，拨柄伸出板边 4.86；USB-C 在 -X 边，探出板边 0.70
#   * 2 个 PDM 麦在 +X 边（顶出声）：声孔 (93.35,30.82) / (92.96,14.31)
#   * WS2812 在 (90.30,21.72)，灯珠顶面 z=3.14
#   * BK7258_L 模组 18 × 25.6，屏蔽罩只盖到 Y≥7.01 → 天线净空段在 Y 0.4–7.0
#   * 板下 2 个 2P 接线座（PH2.0，Ø0.9 × 2 脚）：(22.86,37.25)/(51.53,3.05)
#     本体沉到板下 6.0 → 底座必须在 PCB 下方留出这两处让位（电池仓在中间）
# ---------------------------------------------------------------------------
EXPECT = {
    "board_size": (94.9748, 39.9747),
    "board_thickness": 1.58616,
    "corner_radius": 2.9873,
    "mount_holes": [(3.00, 3.00), (3.00, 37.00), (92.00, 37.00), (92.00, 3.00)],
    "mount_hole_r": 1.35,                    # Ø2.7
    "key_centers": [(24.774, 16.890), (44.580, 16.890)],
    "key_footprint": (14.00, 15.60),         # MX 键体（含侧卡扣）
    "key_body_top": 13.04,
    "key_stem_top": 17.54,
    "key_body_below": -1.31,                 # 键体塑料本身伸到板下 1.31
    "key_pin_below": -1.914,                 # 焊脚（开关针脚）最低点
    "usb_bbox": (-0.688, 15.530, 0.586, 6.112, 24.470, 4.747),
    # USB-C 插头空腔：座体前端面（法线 -X）的内圈 = 插头真正进入的腔。
    # 面板开口必须以此轴线为中心，而不是座体包围盒中心（包围盒含向下伸的固定脚）。
    "usb_cavity": (-0.688, 15.800, 1.816, -0.688, 24.200, 4.476),
    "sw1_body_bbox": (31.141, 34.651, -1.914, 44.042, 40.251, 7.736),
    "sw1_lever_bbox": (37.490, 39.850, 3.810, 40.990, 44.850, 6.310),
    "led_bbox": (33.949, 27.649, 1.586, 38.949, 32.549, 3.206),
    "led_lens_top": 3.206,
    # 板上的两颗“5×5”容易认错，以 STEP 的产品树为准：
    #   LED2 = SK6812RGBW（状态灯）= 5.0 × 4.9 × 1.62 @(36.45, 30.10)，
    #          在**两个大键中间**靠 +Y 边 —— 外壳顶盖要在这里开导光孔；
    #   SW2  = 轻触按键（5.2 × 5.2 × 1.2）@(90.30, 21.72)，在**两颗麦中间**，
    #          外壳**不开孔**（拆壳才能按）。
    "btn_bbox": (87.697, 19.117, 1.636, 92.897, 24.318, 2.836),
    # 充电指示灯 LED1（红色 1206，靠 USB-C 那一侧）。板上有两颗灯：
    #   LED2 = SK6812RGBW（5.2×5.2，整机状态灯，顶面导光孔）
    #   LED1 = LED1206-R-RD_RED（3.0×1.51×0.6，随 TP4054 充电亮）
    "chgled_bbox": (9.836, 36.888, 1.587, 12.836, 38.398, 2.187),
    "mic_ports": [(93.34, 30.82), (92.96, 14.31)],
    "mic_top": 2.496,
    "module_bbox": (59.580, 0.400, 1.590, 77.580, 26.000, 3.790),
    "module_antenna_y": (0.400, 7.010),       # 屏蔽罩起点 = 天线净空段终点
    "jst_bboxes": [(19.861, 34.946, -6.000, 25.861, 39.546, 3.500),
                   (49.227, 0.049, -6.000, 53.827, 6.049, 3.500)],
    "below_board_min_z": -6.000,              # 接线座本体
}
TOL = 0.02


def _bb(solid):
    b = solid.bounding_box()
    return (b.min.X, b.min.Y, b.min.Z, b.max.X, b.max.Y, b.max.Z)


def _size(solid):
    b = solid.bounding_box()
    return (b.size.X, b.size.Y, b.size.Z)


def _center_xy(solid):
    b = solid.bounding_box()
    return ((b.min.X + b.max.X) / 2, (b.min.Y + b.max.Y) / 2)


def _close(a, b, tol=TOL):
    return abs(a - b) <= tol


def _bbox_close(got, want, tol=TOL):
    return all(_close(g, w, tol) for g, w in zip(got, want))


@dataclass
class PcbModel:
    """PCB 的几何事实（全部为 PCB 局部坐标，单位 mm）。"""

    path: Path
    board: tuple            # (x0, y0, z0, x1, y1, z1)
    corner_radius: float
    mount_holes: list       # [(x, y, r)]
    keys: list              # [ {center, footprint, body_top, stem_top, below_board} ]
    switch: dict            # {body, lever, center_x}
    usb: dict               # {bbox, cavity}
    mics: list              # [ {bbox, port, top} ]
    led: dict               # {bbox, center, lens_top}  SK6812RGBW 状态灯
    btn: dict               # {bbox, center, top}       轻触按键 SW2（不开孔）
    chgled: dict            # {bbox, center, top}       红色 1206 充电灯
    module: dict            # {bbox, antenna_y}
    connectors: list        # [bbox]  板下 2P 接线座
    parts: dict             # {name: bbox}
    tall_parts: list        # [(bbox, volume)]
    below_board: list       # [(bbox, solid)] 板下几何
    below_board_min_z: float
    n_solids: int
    solids: list = field(default_factory=list, repr=False)
    warnings: list = field(default_factory=list)

    # -- 便捷属性 ----------------------------------------------------------
    @property
    def size(self):
        x0, y0, _, x1, y1, _ = self.board
        return (x1 - x0, y1 - y0)

    @property
    def thickness(self):
        return self.board[5] - self.board[2]

    @property
    def z_top(self):
        return self.board[5]

    def check(self) -> list:
        """与 EXPECT 表比对，返回问题列表（空 = 全部通过）。"""
        bad = []
        e = EXPECT
        if not _close(self.size[0], e["board_size"][0]) or not _close(
                self.size[1], e["board_size"][1]):
            bad.append(f"板框 {self.size} ≠ 期望 {e['board_size']}")
        if not _close(self.thickness, e["board_thickness"]):
            bad.append(f"板厚 {self.thickness:.3f} ≠ {e['board_thickness']}")
        if not _close(self.corner_radius, e["corner_radius"]):
            bad.append(f"板角 R{self.corner_radius:.3f} ≠ {e['corner_radius']}")

        got = sorted((round(x, 2), round(y, 2)) for x, y, _ in self.mount_holes)
        want = sorted((round(x, 2), round(y, 2)) for x, y in e["mount_holes"])
        if got != want:
            bad.append(f"安装孔 {got} ≠ 期望 {want}")
        for _, _, r in self.mount_holes:
            if not _close(r, e["mount_hole_r"]):
                bad.append(f"安装孔半径 {r:.3f} ≠ {e['mount_hole_r']}")

        got = sorted((k["center"][0], k["center"][1]) for k in self.keys)
        want = sorted(e["key_centers"])
        if len(got) != len(want) or any(
                not (_close(g[0], w[0]) and _close(g[1], w[1]))
                for g, w in zip(got, want)):
            bad.append(f"键轴轴心 {got} ≠ 期望 {want}")
        for k in self.keys:
            if not _close(k["footprint"][0], e["key_footprint"][0], 0.15) or not _close(
                    k["footprint"][1], e["key_footprint"][1], 0.15):
                bad.append(f"键体轮廓 {k['footprint']} ≠ {e['key_footprint']}")
            if not _close(k["body_top"], e["key_body_top"], 0.05):
                bad.append(f"键体顶面 {k['body_top']:.2f} ≠ {e['key_body_top']}")
            if not _close(k["stem_top"], e["key_stem_top"], 0.05):
                bad.append(f"键轴顶面 {k['stem_top']:.2f} ≠ {e['key_stem_top']}")
            if not _close(k["body_below"], e["key_body_below"], 0.05):
                bad.append(f"键体板下 {k['body_below']:.2f} ≠ {e['key_body_below']}")
            if not _close(k["pin_below"], e["key_pin_below"], 0.05):
                bad.append(f"键体焊脚板下 {k['pin_below']:.2f} ≠ {e['key_pin_below']}")

        sw = self.switch
        if not _bbox_close(sw["body"], e["sw1_body_bbox"]):
            bad.append(f"拨动开关本体 {tuple(round(v, 2) for v in sw['body'])} "
                       f"≠ 期望 {e['sw1_body_bbox']}")
        if not _bbox_close(sw["lever"], e["sw1_lever_bbox"]):
            bad.append(f"拨柄 {tuple(round(v, 2) for v in sw['lever'])} "
                       f"≠ 期望 {e['sw1_lever_bbox']}")

        if not _bbox_close(self.usb["bbox"], e["usb_bbox"]):
            bad.append(f"USB-C 座 {tuple(round(v, 2) for v in self.usb['bbox'])} "
                       f"≠ 期望 {e['usb_bbox']}")
        if not _bbox_close(self.usb["cavity"], e["usb_cavity"]):
            bad.append(f"USB 空腔 {tuple(round(v, 2) for v in self.usb['cavity'])} "
                       f"≠ 期望 {e['usb_cavity']}")

        got = sorted((round(m["port"][0], 2), round(m["port"][1], 2)) for m in self.mics)
        want = sorted((round(x, 2), round(y, 2)) for x, y in e["mic_ports"])
        if got != want:
            bad.append(f"麦克风声孔 {got} ≠ 期望 {want}")
        for m in self.mics:
            if not _close(m["top"], e["mic_top"], 0.05):
                bad.append(f"麦克风顶面 {m['top']:.3f} ≠ {e['mic_top']}")

        if not _bbox_close(self.led["bbox"], e["led_bbox"]):
            bad.append(f"SK6812 状态灯 {tuple(round(v, 2) for v in self.led['bbox'])} "
                       f"≠ 期望 {e['led_bbox']}")
        if not _close(self.led["lens_top"], e["led_lens_top"], 0.05):
            bad.append(f"灯珠顶面 {self.led['lens_top']:.3f} ≠ {e['led_lens_top']}")
        if not _bbox_close(self.btn["bbox"], e["btn_bbox"]):
            bad.append(f"轻触按键 {tuple(round(v, 2) for v in self.btn['bbox'])} "
                       f"≠ 期望 {e['btn_bbox']}")

        if not _bbox_close(self.chgled["bbox"], e["chgled_bbox"]):
            bad.append(f"充电灯 {tuple(round(v, 2) for v in self.chgled['bbox'])} "
                       f"≠ 期望 {e['chgled_bbox']}")

        if not _bbox_close(self.module["bbox"], e["module_bbox"]):
            bad.append(f"BK7258 模组 {tuple(round(v, 2) for v in self.module['bbox'])} "
                       f"≠ 期望 {e['module_bbox']}")
        if not _bbox_close(self.module["antenna_y"], e["module_antenna_y"]):
            bad.append(f"天线净空段 Y {self.module['antenna_y']} "
                       f"≠ 期望 {e['module_antenna_y']}")

        got = [tuple(round(v, 2) for v in c) for c in self.connectors]
        want = [tuple(round(v, 2) for v in c) for c in e["jst_bboxes"]]
        if len(got) != len(want) or any(not _bbox_close(g, w) for g, w in zip(got, want)):
            bad.append(f"板下接线座 {got} ≠ 期望 {want}")

        if not _close(self.below_board_min_z, e["below_board_min_z"], 0.05):
            bad.append(f"板底最低点 {self.below_board_min_z:.2f} "
                       f"≠ {e['below_board_min_z']}")
        return bad

    def max_z_near(self, x: float, y: float, radius: float) -> float:
        """(x,y) 附近 radius 圆柱内，PCB 上最高的实际几何点 Z（局部坐标）。

        用真实几何求交而不是包围盒——EasyEDA 的一体化实体经常把低矮的座子与
        高大的套管包在同一个包围盒里，用 bbox 会过于保守。
        """
        from build123d import Align, Cylinder, Pos

        zs = []
        matches = []
        for s in self.solids:
            bb = _bb(s)
            dx = max(bb[0] - x, 0.0, x - bb[3])
            dy = max(bb[1] - y, 0.0, y - bb[4])
            if (dx * dx + dy * dy) ** 0.5 >= radius:
                continue
            matches.append((s, bb))
        if not matches:
            return self.z_top
        z0 = min(bb[2] for _, bb in matches) - 2.0
        z1 = max(bb[5] for _, bb in matches) + 2.0
        probe = Pos(x, y, z0) * Cylinder(
            radius, z1 - z0, align=(Align.CENTER, Align.CENTER, Align.MIN))
        for s, _ in matches:
            part = s & probe
            if part is None:
                continue
            zs.extend(v.Z for v in part.vertices())
        return max(zs) if zs else self.z_top

    def report(self) -> dict:
        return {
            "source": str(self.path),
            "solids": self.n_solids,
            "board": {
                "bbox": self.board,
                "size": self.size,
                "thickness": round(self.thickness, 4),
                "corner_radius": round(self.corner_radius, 4),
            },
            "mount_holes": self.mount_holes,
            "keys": self.keys,
            "switch": self.switch,
            "usb": self.usb,
            "mics": self.mics,
            "led": self.led,
            "btn": self.btn,
            "chgled": self.chgled,
            "module": self.module,
            "connectors": self.connectors,
            "below_board_min_z": round(self.below_board_min_z, 3),
            "tall_parts": [{"bbox": [round(v, 2) for v in bb],
                            "volume": round(v, 2)} for bb, v in self.tall_parts],
            "warnings": self.warnings,
        }


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------
def load(path: Path | None = None, verbose: bool = True) -> PcbModel:
    path = Path(path) if path else find_pcb_step()
    if not path.exists():
        raise FileNotFoundError(f"找不到 PCB STEP：{path}")

    compound = import_step(str(path))
    print(f"STEP 导入完成: {path.name}", flush=True)
    solids = [s for s in compound.solids() if s.volume > 0.5]
    if verbose:
        print(f"STEP: {path.name}  实体 {len(solids)} 个（已滤除零体积碎片）", flush=True)

    # ---- 1. 找板体：XY 面积最大且很薄的实体 ------------------------------
    def xy_area(s):
        sx, sy, _ = _size(s)
        return sx * sy

    thin = [s for s in solids if _size(s)[2] < 4.0 and xy_area(s) > 1000]
    if not thin:
        raise RuntimeError("STEP 里没找到板体（薄且 XY 面积大的实体）")
    board = max(thin, key=xy_area)
    board_bb = _bb(board)

    # ---- 2. 板角圆角：底面的外圈圆边 -------------------------------------
    bottom = min(board.faces(), key=lambda f: f.center().Z)
    corner_r = None
    for e in bottom.outer_wire().edges():
        if e.geom_type == GeomType.CIRCLE and getattr(e, "radius", None):
            corner_r = e.radius
    if corner_r is None:
        raise RuntimeError("无法从板框外圈读出圆角半径")

    # ---- 3. 安装孔：顶面内圈里的 Ø2.7 圆 --------------------------------
    top = max((f for f in board.faces() if f.normal_at().Z > 0.99),
              key=lambda f: f.area)
    holes = []
    for w in top.inner_wires():
        edges = w.edges()
        # EasyEDA 导出的圆孔一般是 2 段半圆，所以要求“全部是圆边 + 方形包围盒”
        if not edges or any(e.geom_type != GeomType.CIRCLE for e in edges):
            continue
        fb = w.bounding_box()
        if not _close(fb.size.X, fb.size.Y, 0.01):
            continue
        r = fb.size.X / 2
        if 1.2 < r < 1.5:                      # Ø2.7 → r=1.35
            # 注意：Wire.center() 返回的是“质量中心”，对圆孔会偏一个半径；
            # 必须用包围盒中心才是真正的孔心。
            c = fb.center()
            holes.append((round(c.X, 3), round(c.Y, 3), round(r, 4)))
    holes.sort()

    # ---- 4. 键轴：14.0 × 15.6 的方块（MX 键体） -------------------------
    keys = []
    for s in solids:
        sx, sy, _ = _size(s)
        bb = _bb(s)
        if _close(sx, EXPECT["key_footprint"][0], 0.15) and _close(
                sy, EXPECT["key_footprint"][1], 0.15) and bb[5] > 10.0:
            cx, cy = _center_xy(s)
            # 该键位 footprint 内所有实体 → 键体 / 轴顶 / 板下高度
            patch = [t for t in solids
                     if _bb(t)[0] >= bb[0] - 0.2 and _bb(t)[3] <= bb[3] + 0.2
                     and _bb(t)[1] >= bb[1] - 0.2 and _bb(t)[4] <= bb[4] + 0.2]
            # 键体 = 同一 14 × 15.6 轮廓的上下两半（下壳已伸到板下）
            body = [t for t in patch if _close(_size(t)[0], sx, 0.15)
                    and _close(_size(t)[1], sy, 0.15)]
            keys.append({
                "center": (round(cx, 3), round(cy, 3)),
                "footprint": (round(sx, 3), round(sy, 3)),
                "body_top": round(bb[5], 3),
                "stem_top": round(max(_bb(t)[5] for t in patch), 3),
                "body_below": round(min(_bb(t)[2] for t in body), 3),
                "pin_below": round(min(_bb(t)[2] for t in patch), 3),
            })
    keys.sort(key=lambda k: k["center"][0])

    # ---- 5. 拨动开关：本体 12.9 × 5.6 × 9.65 + 伸出板外的拨柄 ------------
    sw_body = None
    for s in solids:
        sx, sy, sz = _size(s)
        if 12.5 < sx < 13.5 and 5.2 < sy < 6.0 and sz > 9.0:
            sw_body = _bb(s)
    if sw_body is None:
        raise RuntimeError("找不到拨动开关本体（12.9 × 5.6 × 9.65）")
    sw_lever = None
    for s in solids:
        bb = _bb(s)
        if bb[4] > board_bb[4] + 0.5 and _size(s)[2] < 3.0:
            sw_lever = bb
    if sw_lever is None:
        raise RuntimeError("找不到拨动开关拨柄（伸出板边、厚 <3）")
    switch = {
        "body": tuple(round(v, 3) for v in sw_body),
        "lever": tuple(round(v, 3) for v in sw_lever),
        # 电气中心 = 本体 X 中心（三个信号脚中间那只）；拨柄在模型里停在行程一端
        "center_x": round((sw_body[0] + sw_body[3]) / 2, 3),
    }

    # ---- 6. USB-C 座 + 插头空腔 -----------------------------------------
    usb_solid = None
    for s in solids:
        bb = _bb(s)
        sx, sy, sz = _size(s)
        if bb[0] < 1.0 and 8.5 < sy < 9.5 and 3.5 < sz < 5.0:
            usb_solid = s
            usb_bb = bb
    if usb_solid is None:
        raise RuntimeError("找不到 USB-C 座（x0<1、Y 8.5–9.5、Z 3.5–5）")
    # 插头空腔：座体最前端面（法线 -X）的内圈
    best = None
    for f in usb_solid.faces():
        if f.normal_at().X > -0.9:
            continue
        if abs(f.bounding_box().min.X - usb_bb[0]) > 0.2:
            continue
        for w in f.inner_wires():
            wb = w.bounding_box()
            a = wb.size.Y * wb.size.Z
            if best is None or a > best[0]:
                best = (a, wb)
    if best is None:
        raise RuntimeError("找不到 USB-C 插头空腔（座体前端面的内圈）")
    wb = best[1]
    usb = {
        "bbox": tuple(round(v, 3) for v in usb_bb),
        "cavity": tuple(round(v, 3) for v in
                        (wb.min.X, wb.min.Y, wb.min.Z, wb.max.X, wb.max.Y, wb.max.Z)),
    }

    # ---- 7. PDM 硅麦：1.85 × 2.75 × 0.91，声孔在顶面 ---------------------
    mics = []
    for s in solids:
        sx, sy, sz = _size(s)
        bb = _bb(s)
        if 1.7 < sx < 2.0 and 2.6 < sy < 2.9 and 0.8 < sz < 1.0 \
                and _close(bb[2], board_bb[5], 0.02):
            # 顶面内圈里最小的那个 = 声孔（Ø0.35）
            top_f = max((f for f in s.faces() if f.normal_at().Z > 0.99),
                        key=lambda f: f.area)
            port = None
            if top_f is not None:
                ws = [w for w in top_f.inner_wires()]
                if ws:
                    w0 = min(ws, key=lambda w: w.bounding_box().size.X
                             * w.bounding_box().size.Y)
                    c = w0.bounding_box().center()
                    port = (round(c.X, 3), round(c.Y, 3))
            if port is None:
                cx, cy = _center_xy(s)
                port = (round(cx, 3), round(cy, 3))
            mics.append({"bbox": tuple(round(v, 3) for v in bb),
                         "port": port, "top": round(bb[5], 3)})
    mics.sort(key=lambda m: m["port"][1])

    # ---- 8. 状态灯 LED2 = SK6812RGBW：5.0 × 4.9 × 1.62 -------------------
    # 位置已用 STEP 的产品树核实（LED2 的实例原点 = 36.449, 30.099）：
    # 它在**两个大键中间**、靠 +Y 边 —— 顶盖导光孔开在这里。
    # 注意别认成 (90.30,21.72) 那颗 5.2 × 5.2 × 1.2：那是两颗麦中间的轻触
    # 按键 SW2，外壳不需要开孔（见 §8b）。
    led_bb = None
    for s in solids:
        sx, sy, sz = _size(s)
        if 4.8 < sx < 5.2 and 4.7 < sy < 5.1 and 1.5 < sz < 1.75:
            if led_bb is not None:
                raise RuntimeError("找到两颗疑似 SK6812（5.0 × 4.9 × 1.62）")
            led_bb = _bb(s)
    if led_bb is None:
        raise RuntimeError("找不到 SK6812RGBW 封装体（5.0 × 4.9 × 1.62）")
    lens_top = led_bb[5]
    for s in solids:
        bb = _bb(s)
        if (bb[0] >= led_bb[0] - 0.2 and bb[3] <= led_bb[3] + 0.2
                and bb[1] >= led_bb[1] - 0.2 and bb[4] <= led_bb[4] + 0.2
                and bb[2] >= led_bb[2] and bb[5] > lens_top):
            lens_top = bb[5]
    led = {
        "bbox": tuple(round(v, 3) for v in led_bb),
        "center": (round((led_bb[0] + led_bb[3]) / 2, 3),
                   round((led_bb[1] + led_bb[4]) / 2, 3)),
        "lens_top": round(lens_top, 3),
    }

    # ---- 8a. 轻触按键 SW2（两颗麦中间，5.2 × 5.2 × 1.2）：只记录，不开孔 --
    btn_bb = None
    for s in solids:
        sx, sy, sz = _size(s)
        if 5.1 < sx < 5.3 and 5.1 < sy < 5.3 and 1.1 < sz < 1.3:
            btn_bb = _bb(s)
    if btn_bb is None:
        raise RuntimeError("找不到轻触按键 SW2（5.2 × 5.2 × 1.2）")
    btn = {
        "bbox": tuple(round(v, 3) for v in btn_bb),
        "center": (round((btn_bb[0] + btn_bb[3]) / 2, 3),
                   round((btn_bb[1] + btn_bb[4]) / 2, 3)),
        "top": round(btn_bb[5], 3),
    }

    # ---- 8b. 充电指示 LED1：红色 1206（3.0 × 1.51 × 0.6，贴板顶面） ------
    # 与 R1206 区别：LED 的 3D 模型是 3.0 × 1.51，电阻是 3.2 × 1.6，尺寸可区分；
    # 再用 EXPECT 里的坐标卡一遍（同一颗板上还有一颗 3.2 × 1.7 的元件）。
    chg_bb = None
    for s in solids:
        sx, sy, sz = _size(s)
        bb = _bb(s)
        if 2.9 < sx < 3.1 and 1.4 < sy < 1.6 and 0.5 < sz < 0.7 \
                and _close(bb[2], board_bb[5], 0.02):
            if chg_bb is not None:
                raise RuntimeError("找到两颗疑似充电灯（3.0 × 1.51 × 0.6）")
            chg_bb = bb
    if chg_bb is None:
        raise RuntimeError("找不到充电指示灯（3.0 × 1.51 × 0.6）")
    chgled = {
        "bbox": tuple(round(v, 3) for v in chg_bb),
        "center": (round((chg_bb[0] + chg_bb[3]) / 2, 3),
                   round((chg_bb[1] + chg_bb[4]) / 2, 3)),
        "top": round(chg_bb[5], 3),
    }

    # ---- 9. BK7258_L 模组 + 屏蔽罩范围（天线净空段） ---------------------
    mod_bb = None
    for s in solids:
        sx, sy, sz = _size(s)
        if 17.5 < sx < 18.5 and 25.0 < sy < 26.2 and 2.0 < sz < 2.4:
            mod_bb = _bb(s)
            mod_solid = s
    if mod_bb is None:
        raise RuntimeError("找不到 BK7258_L 模组（18 × 25.6 × 2.2）")
    # 屏蔽罩 = 模组最高的那块大平面（z≈3.79），其 -Y 端到模组边缘就是天线净空段
    shield = None
    for f in mod_solid.faces():
        if f.normal_at().Z > 0.99 and f.area > 100.0:
            shield = f.bounding_box()
    if shield is None:
        raise RuntimeError("找不到 BK7258 模组屏蔽罩顶面")
    module = {
        "bbox": tuple(round(v, 3) for v in mod_bb),
        "antenna_y": (round(mod_bb[1], 3), round(shield.min.Y, 3)),
    }

    # ---- 10. 板下 2P 接线座（喇叭 / 电池）：6 × 4.6，沉到板下 6.0 --------
    conns = []
    for s in solids:
        sx, sy, sz = _size(s)
        bb = _bb(s)
        if bb[2] < -4.0 and min(sx, sy) > 4.3 and max(sx, sy) > 5.7 and sz > 8.0:
            conns.append(tuple(round(v, 3) for v in bb))
    conns.sort()

    # ---- 11. 其它：板底最低点、板上高元件、板下几何 ----------------------
    others = [s for s in solids if s is not board]
    below_min = min(_bb(s)[2] for s in others)
    tall = []
    below = []
    for s in others:
        bb = _bb(s)
        if bb[5] > board_bb[5] + 1.0:
            tall.append((bb, s.volume))
        if bb[2] < -0.05:
            below.append((bb, s))
    tall.sort(key=lambda t: -t[0][5])
    below.sort(key=lambda t: t[0][2])

    m = PcbModel(
        path=path,
        board=tuple(round(v, 4) for v in board_bb),
        corner_radius=round(corner_r, 4),
        mount_holes=holes,
        keys=keys,
        switch=switch,
        usb=usb,
        mics=mics,
        led=led,
        btn=btn,
        chgled=chgled,
        module=module,
        connectors=conns,
        parts={"usb": usb["bbox"], "sw1_body": switch["body"],
               "sw1_lever": switch["lever"], "led": led["bbox"],
               "btn": btn["bbox"],
               "chgled": chgled["bbox"],
               "module": module["bbox"]},
        tall_parts=tall,
        below_board=below,
        below_board_min_z=round(below_min, 3),
        n_solids=len(solids),
        solids=solids,
    )
    problems = m.check()
    if problems:
        m.warnings.extend(problems)
        raise AssertionError(
            "PCB 与外壳的设计基准不一致，请先更新 enclosure.py / EXPECT 表：\n  - "
            + "\n  - ".join(problems))
    return m


def dump(m: PcbModel, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(m.report(), ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")


if __name__ == "__main__":
    model = load()
    print(json.dumps(model.report(), ensure_ascii=False, indent=2))
    print("\n✓ 全部锚点与 EXPECT 表一致")
