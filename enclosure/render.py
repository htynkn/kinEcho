"""渲染脚本：读 output/ 的 STL + PCB STEP，matplotlib 出装配/爆炸/内腔视图。"""
import json
import time
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

HERE = Path(__file__).resolve().parent
OUT = HERE / "output"
RENDER = HERE / "render"
RENDER.mkdir(exist_ok=True)

# PCB 局部 → 外壳坐标的平移量，直接从 pcb_report.json + 建模参数算
import sys
sys.path.insert(0, str(HERE))
from enclosure import WALL, WALL_X, CLEAR, Z_PCB_BOT, Z_TOP  # noqa: E402

_bb = json.loads((OUT / "pcb_report.json").read_text())["board"]["bbox"]
DX = WALL_X + CLEAR - _bb[0]
DY = (WALL + CLEAR) - _bb[1]
DZ = Z_PCB_BOT


def setup_cjk() -> bool:
    from matplotlib import font_manager
    for p in ["/System/Library/Fonts/PingFang.ttc",
              "/System/Library/Fonts/Hiragino Sans GB.ttc",
              "/System/Library/Fonts/STHeiti Light.ttc",
              "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
              "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"]:
        try:
            if not Path(p).exists():
                continue
            font_manager.fontManager.addfont(p)
            name = font_manager.FontProperties(fname=p).get_name()
            plt.rcParams["font.family"] = [name, "DejaVu Sans"]
            return True
        except Exception:
            continue
    return False


CJK = setup_cjk()


def T(zh: str, en: str) -> str:
    return zh if CJK else en


def refine(V, max_rad=2.0, depth=4):
    """把外接圆半径 > max_rad 的大三角形递归四分。

    平面在 STL 里只切成 2 个巨大三角形，matplotlib 的 Poly3DCollection 按
    三角形平均深度排序，大三角形会把前后关系排错（出现穿模条纹）。细分后
    每个三角形都很小，排序基本正确。
    """
    V = V.copy()
    for _ in range(depth):
        C = V.mean(axis=1)
        rad = np.max(np.linalg.norm(V - C[:, None, :], axis=2), axis=1)
        big = np.where(rad > max_rad)[0]
        if big.size == 0:
            break
        a, b, c = V[big, 0], V[big, 1], V[big, 2]
        ab, bc, ca = (a + b) / 2, (b + c) / 2, (c + a) / 2
        quads = np.stack([
            np.stack([a, ab, ca], axis=1),
            np.stack([ab, b, bc], axis=1),
            np.stack([ca, bc, c], axis=1),
            np.stack([ab, bc, ca], axis=1),
        ], axis=1)
        V = np.concatenate([np.delete(V, big, axis=0), quads.reshape(-1, 3, 3)])
    return V


def load_stl(path, min_area=0.0):
    data = open(path, "rb").read()
    if b"facet normal" in data[:2000]:
        toks = data.decode("ascii", "ignore").split()
        idx = [i for i, t in enumerate(toks) if t == "vertex"]
        v = np.array([[float(toks[i + 1]), float(toks[i + 2]), float(toks[i + 3])]
                      for i in idx])
        verts = v.reshape(-1, 3, 3)
    else:
        n = np.frombuffer(data[80:84], dtype="<u4")[0]
        rec = np.frombuffer(data[84:84 + n * 50], dtype=np.dtype([
            ("n", "<f4", 3), ("v", "<f4", (3, 3)), ("attr", "<u2")]))
        verts = rec["v"].astype(np.float64)
    if min_area > 0:
        area = 0.5 * np.linalg.norm(
            np.cross(verts[:, 1] - verts[:, 0], verts[:, 2] - verts[:, 0]), axis=1)
        verts = verts[area >= min_area]
    print(f"  {Path(path).name:22s} {len(verts):7d} 三角形")
    return verts


def load_pcb_stl():
    """从 STEP 现场网格化 PCB（PCB 局部坐标），缓存为 STL。"""
    cache = OUT / "PCB.stl"
    if not cache.exists():
        from build123d import import_step, export_stl
        import pcb_model
        shape = import_step(str(pcb_model.find_pcb_step()))
        export_stl(shape, str(cache), tolerance=0.3, angular_tolerance=0.4)
    return load_stl(cache, min_area=0.05)


def light_dir(elev, azim):
    el, az = np.radians(elev), np.radians(azim)
    d = np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])
    return (d + np.array([0.15, 0.1, 0.45])) / np.linalg.norm(d + np.array([0.15, 0.1, 0.45]))


def shade(verts, rgb, light):
    n = np.cross(verts[:, 1] - verts[:, 0], verts[:, 2] - verts[:, 0])
    n = n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-12)
    d = n @ light
    spec = np.clip(d, 0, 1) ** 60 * 0.30
    k = np.clip(0.35 + 0.62 * np.abs(d) + spec, 0, 1.08)
    return np.clip(np.asarray(rgb)[None, :] * k[:, None], 0, 1)


def draw_view(ax, parts, elev, azim, title, center=None, radius=None, cull=True):
    light = light_dir(elev, azim)
    # 相机方向（从视点中心指向相机）：只画朝向相机的三角形，
    # 否则 matplotlib 的深度排序会让内壁/背面“透”出来，形成假孔洞。
    el, az = np.radians(elev), np.radians(azim)
    cam = np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])
    faces, cols = [], []
    for verts, rgb in parts:
        if cull:
            n = np.cross(verts[:, 1] - verts[:, 0], verts[:, 2] - verts[:, 0])
            keep = n @ cam > 0
            verts = verts[keep]
        faces.append(verts)
        cols.append(shade(verts, rgb, light))
    verts = np.concatenate(faces)
    cols = np.concatenate(cols)
    # 所有零件合成一个 collection：matplotlib 只在同一个 collection 内部按
    # 三角形深度排序，分开 add 的话就是「后加的整个盖在前面」，会穿模。
    pc = Poly3DCollection(verts, facecolors=cols, edgecolors="none",
                          zsort="average")
    ax.add_collection3d(pc)
    allv = verts.reshape(-1, 3)
    if center is None:
        mn, mx = allv.min(0), allv.max(0)
        c = (mn + mx) / 2
        r = (mx - mn) / 2 * 1.06 + 1.0
    else:
        c = np.asarray(center, dtype=float)
        r = np.asarray(radius, dtype=float)
    ax.set_xlim(c[0] - r[0], c[0] + r[0])
    ax.set_ylim(c[1] - r[1], c[1] + r[1])
    ax.set_zlim(c[2] - r[2], c[2] + r[2])
    ax.set_box_aspect((r[0], r[1], r[2]))
    ax.view_init(elev=elev, azim=azim)
    ax.set_proj_type("persp")
    ax.set_axis_off()
    ax.set_title(title, fontsize=11, pad=0)


def translate(verts, dxyz):
    return verts + np.asarray(dxyz)


t0 = time.time()
base = refine(load_stl(OUT / "Base_lowres.stl"))
lid = refine(load_stl(OUT / "Lid_lowres.stl"))
panel = refine(load_stl(OUT / "Panel_lowres.stl"))
pcb = refine(load_pcb_stl()) + np.array([DX, DY, DZ])
print(f"  细分后: base {len(base)} / lid {len(lid)} / pcb {len(pcb)} / "
      f"panel {len(panel)} 三角形")

ORANGE = (0.96, 0.47, 0.16)
BLUE = (0.24, 0.45, 0.72)
GREEN = (0.15, 0.55, 0.30)
YELLOW = (0.90, 0.75, 0.20)

# 整体视野（装配体尺寸 99.8 × 45.2 × 44.7，含面板凸边框）
CTR = (49.9, 22.6, 22.4)
RAD = (57.0, 29.0, 27.0)

WHITE = (0.86, 0.90, 0.94)
assembled = [(base, ORANGE), (pcb, GREEN), (lid, BLUE), (panel, WHITE)]
exploded = [(base, ORANGE), (translate(pcb, (0, 0, 26)), GREEN),
            (translate(lid, (0, 0, 52)), BLUE),
            (translate(panel, (0, 0, 68)), WHITE)]

fig = plt.figure(figsize=(15, 10), dpi=160, facecolor="white")
views = [
    (assembled, 24, 135, T("装配等轴（喇叭端 / Type-C）", "Assembled (speaker end)")),
    (assembled, 24, 45, T("装配等轴（拨柄侧）", "Assembled (switch side)")),
    (exploded, 18, 120, T("爆炸图", "Exploded")),
    (assembled, 89, -90, T("俯视：双键窗 / 双麦孔 / 导光孔", "Top: keys / mics / LED")),
    ([(lid, BLUE)], -32, -60, T("顶盖内表面：导声管 / 立柱 / 竖筋", "Lid underside")),
    ([(base, ORANGE)], -30, -60, T("底座：喇叭仓 / 电池仓 / 螺丝柱", "Base interior")),
]
for i, (parts, elev, azim, title) in enumerate(views, 1):
    ax = fig.add_subplot(2, 3, i, projection="3d")
    draw_view(ax, parts, elev, azim, title, CTR, RAD)
fig.suptitle(T("KinEcho 小伴音盒 — Base / PCB / Lid",
               "KinEcho Enclosure - Base / PCB / Lid"), fontsize=16)
fig.subplots_adjust(left=0.01, right=0.99, top=0.94, bottom=0.01,
                    wspace=0.0, hspace=0.05)
fig.savefig(RENDER / "enclosure_views.png", facecolor="white")
plt.close(fig)

fig = plt.figure(figsize=(11, 8), dpi=160, facecolor="white")
ax = fig.add_subplot(111, projection="3d")
draw_view(ax, exploded, 20, 130, "", CTR, RAD)
fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
fig.savefig(RENDER / "enclosure_exploded.png", facecolor="white")
plt.close(fig)

# 底面：螺丝沉孔 + 防滑垫槽
fig = plt.figure(figsize=(6.5, 5), dpi=160, facecolor="white")
ax = fig.add_subplot(111, projection="3d")
draw_view(ax, [(base, ORANGE)], -89, -90, T("底座底面", "Base bottom"), CTR, RAD)
fig.tight_layout()
fig.savefig(RENDER / "base_bottom.png", facecolor="white")
plt.close(fig)

# 前脸：出音栅（喇叭在板下左前角，朝 -Y）+ 顶盖/面板开孔
fig = plt.figure(figsize=(9, 5), dpi=160, facecolor="white")
ax = fig.add_subplot(111, projection="3d")
draw_view(ax, assembled, 6, -90, T("前脸：出音栅 / Type-C / 拨柄",
                                   "Front: grille / USB-C / switch"), CTR, RAD)
fig.tight_layout()
fig.savefig(RENDER / "front_grille.png", facecolor="white")
plt.close(fig)

# 顶盖开口（俯视）：4 处开孔 —— 2 键窗 / 状态灯阶孔 / 充电灯孔 / 2 麦孔
fig = plt.figure(figsize=(13, 6), dpi=170, facecolor="white")
ax = fig.add_subplot(111, projection="3d")
draw_view(ax, [(lid, BLUE)], 90, -90, T("顶盖俯视：键窗 / 状态灯 / 充电灯 / 双麦孔",
                                       "Lid top: all openings"), CTR, RAD)
fig.tight_layout()
fig.savefig(RENDER / "lid_top.png", facecolor="white")
plt.close(fig)

# 状态灯 + 充电灯 + 麦孔：局部放大（2 倍）
def zoom_view(parts, elev, azim, title, center, radius, path):
    fig = plt.figure(figsize=(9, 6), dpi=170, facecolor="white")
    ax = fig.add_subplot(111, projection="3d")
    draw_view(ax, parts, elev, azim, title, center, radius)
    fig.tight_layout()
    fig.savefig(path, facecolor="white")
    plt.close(fig)


zoom_view([(lid, BLUE), (panel, WHITE)], 62, -50,
          T("状态灯导光孔（Ø7→Ø5→Ø3.4 + 面板 Ø3.6）",
            "Status LED light pipe"),
          (92.7, 24.3, Z_TOP - 0.5), (11, 11, 9), RENDER / "led_port.png")
zoom_view([(lid, BLUE), (panel, WHITE)], 62, 40,
          T("充电灯导光孔（Ø4.2→Ø2.8 + 面板 Ø3.0）",
            "Charge LED light pipe"),
          (13.7, 39.0, Z_TOP - 0.5), (11, 11, 9), RENDER / "chg_port.png")

# 面板：顶面开孔（键窗 / 双麦孔 / 两个导光孔）
fig = plt.figure(figsize=(9, 4.5), dpi=160, facecolor="white")
ax = fig.add_subplot(111, projection="3d")
draw_view(ax, [(panel, WHITE)], 90, -90, T("亚克力面板（Panel.dxf）",
                                          "Acrylic panel"), CTR, RAD)
fig.tight_layout()
fig.savefig(RENDER / "panel.png", facecolor="white")
plt.close(fig)

print(f"渲染完成 {time.time() - t0:.1f}s → {RENDER}")
