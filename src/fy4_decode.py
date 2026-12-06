# -*- coding: utf-8 -*-
"""FY-4A/4B AGRI L1 全圆盘标称产品(NOM)解码器
用法:
  fy4_decode.exe <文件.HDF>                    列出文件信息与全部通道
  fy4_decode.exe <文件.HDF> 11                渲染 CH_11 (10.8um 红外窗)
  fy4_decode.exe <文件.HDF> all [输出目录]     渲染全部通道 PNG
  fy4_decode.exe <文件.HDF> tc [输出目录]      真彩色/伪真彩色合成
输出默认: D:\\HAM\\Weather Demode\\FY\\出图\\<卫星>\\<观测日期_时次>\\
         (可用第3个参数指定其他输出目录)
仅支持 NOM L1 (含 Data/NOMChannelxx 数据组); 只有导航数据的样例文件会提示无图像。
"""
import sys, os, re, io, zlib, struct, json, shutil
import numpy as np
import h5py
from PIL import Image, ImageDraw, ImageFont

# 出图根目录: 环境变量 FY4_OUT_ROOT 可覆盖, 默认 <用户>\\Pictures\\FY4
OUT_ROOT = os.environ.get(
    "FY4_OUT_ROOT",
    os.path.join(os.path.expanduser("~"), "Pictures", "FY4"))

def downloads_dir():
    """Windows 系统下载文件夹 (SHGetKnownFolderPath, 用户改过位置也能取到)"""
    try:
        import ctypes
        g = ctypes.GUID("{374DE290-123F-4565-9164-39C4925E467B}")  # FOLDERID_Downloads
        buf = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(g), 0, None, ctypes.byref(buf)) == 0 and buf.value:
            p = buf.value
            ctypes.windll.ole32.CoTaskMemFree(buf)
            return p
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "Downloads")

def default_outdir(path, base=None):
    """输出到 <base>\\<卫星>\\<观测日期_时次>\\；base 空则用默认出图根目录"""
    root = base or OUT_ROOT
    sat, stamp = "", ""
    try:
        with h5py.File(path, "r") as f:
            a = f.attrs
            sat = a.get("Satellite Name", b"").decode(errors="replace").strip()
            date = a.get("Observing Beginning Date", b"").decode(errors="replace").strip()
            tim = a.get("Observing Beginning Time", b"").decode(errors="replace").strip()
        if date:
            stamp = date.replace("-", "")
            if tim:
                stamp += "_" + tim[:5].replace(":", "")
    except Exception:
        pass
    if not stamp:
        m = re.search(r"_(\d{8})_(\d{6})_", os.path.basename(path))
        if m:
            stamp = f"{m.group(1)}_{m.group(2)[:4]}"
    if not sat:
        m2 = re.match(r"(FY\d[A-Z]?)", os.path.basename(path).upper())
        sat = m2.group(1) if m2 else "UNKNOWN"
    return os.path.join(root, sat, stamp)

def save_png(path, img_u8):
    h, w = img_u8.shape
    raw = b"".join(b"\x00" + img_u8[i].tobytes() for i in range(h))
    def chunk(t, d):
        c = t + d
        return struct.pack(">I", len(d)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 6))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as fh:
        fh.write(png)

def list_file(path):
    with h5py.File(path, "r") as f:
        a = f.attrs
        print("卫星:", a.get("Satellite Name", b"?").decode(errors="replace"),
              "| 仪器:", a.get("Sensor Name", b"?").decode(errors="replace"),
              "| 观测:", a.get("Observing Beginning Date", b"?").decode(errors="replace"),
              a.get("Observing Beginning Time", b"?").decode(errors="replace"))
        groups = [k for k in f.keys() if isinstance(f[k], h5py.Group)]
        print("根组:", groups)
        if "Data" not in groups:
            print("\n!! 本文件没有图像数据组。")
            print("   当前文件只含导航/质检数据 —— 请重新订购完整 L1 NOM 产品。")
            return []
        names = sorted(k for k in f["Data"].keys()
                       if k.startswith("NOMChannel"))
        print(f"\n图像通道 {len(names)} 个:")
        for n in names:
            ds = f["Data"][n]
            print(f"  {chan_label(n)}: shape={ds.shape}")
        return names

def cal_name(n):
    """NOMChannel11 -> CALChannel11"""
    return n.replace("NOMChannel", "CALChannel")

# FY-4B AGRI 15 通道中心波长 (NSMC 官方仪器页面):
# 13=10.8um 主红外窗(看云图首选), 9/10/11=高/中/低层水汽, 7/8=3.75um 高/低增益, 15=13.3um CO2
FY4B_WAVES = {1: "0.47", 2: "0.65", 3: "0.825", 4: "1.379", 5: "1.61",
              6: "2.25", 7: "3.75H", 8: "3.75L", 9: "6.25", 10: "6.95",
              11: "7.42", 12: "8.55", 13: "10.8", 14: "12.0", 15: "13.3"}

def chan_label(n):
    m = re.search(r"(\d+)$", n)
    w = FY4B_WAVES.get(int(m.group(1)), "") if m else ""
    return n.replace("NOMChannel", "CH_") + (f"[{w}um]" if w else "")

def dn_phys(ds, cal):
    dn = ds[...].astype(np.int32)
    lut = np.asarray(cal[...], dtype=np.float32).ravel()
    mask = (dn < 0) | (dn >= len(lut))  # 12bit DN 0~4095, 65535=填充值
    dn = np.clip(dn, 0, len(lut) - 1)
    val = lut[dn]
    val[mask] = np.nan
    return val

def render(val, kind):
    v = np.nan_to_num(val, nan=np.nan)
    img = np.zeros(v.shape, dtype=np.uint8)
    if kind == "IR":      # 亮温 190~330K, 冷=白
        m = np.isfinite(v)
        img[m] = np.clip((330.0 - v[m]) / 140.0 * 255, 0, 255)
    else:                 # 反照率 0~100%, 99.5% 拉伸
        m = np.isfinite(v)
        if m.sum():
            hi = np.percentile(v[m], 99.5)
            img[m] = np.clip(v[m] / max(hi, 1e-6) * 255, 0, 255)
    return img

def detect_kind(val):
    fin = val[np.isfinite(val)]
    if len(fin) == 0:
        return "IR"
    return "IR" if np.percentile(fin, 99) > 150 else "VIS"

# ---------------- 地理叠加: GEO 透视投影正向公式 ----------------
# 数据文件 (Natural Earth 10m SHP 来自 SatDump resources, 打包时 --add-data 嵌入)
MAP_FILES = {
    "coast_shp": "ne_10m_coastline.shp",
    "border_shp": "ne_10m_admin_0_countries.shp",
    "coast_geojson": "ne_110m_coastline.geojson",
}
A_AXIS = 6378137.0
E2 = 0.00669438

def _data_path(name):
    """定位数据文件: exe(_MEIPASS) → 脚本目录 → data/ 子目录 → 上级 data/"""
    base = os.path.dirname(os.path.abspath(__file__))
    cands = [os.path.join(base, name),
             os.path.join(base, "data", name),
             os.path.join(base, os.pardir, "data", name)]
    if getattr(sys, "frozen", False):
        cands.insert(0, os.path.join(sys._MEIPASS, name))
    for p in cands:
        if os.path.isfile(p):
            return p
    return None

def load_shp_polylines(path):
    """ESRI Shapefile 主文件解析 (Polyline 类型3 / Polygon 类型5) → 线段列表"""
    segs = []
    with open(path, "rb") as fh:
        data = fh.read()
    off, n = 100, len(data)          # 跳过 100 字节主头
    while off + 8 <= n:
        reclen = struct.unpack(">i", data[off + 4:off + 8])[0]   # 字数(16bit)
        body = data[off + 8:off + 8 + reclen * 2]
        off += 8 + reclen * 2
        if len(body) < 44:
            break
        stype = struct.unpack("<i", body[0:4])[0]
        if stype not in (3, 5):
            continue
        nparts, npoints = struct.unpack("<2i", body[36:44])
        if npoints <= 0 or nparts <= 0:
            continue
        parts = struct.unpack(f"<{nparts}i", body[44:44 + nparts * 4])
        pts = np.frombuffer(body, dtype="<f8", count=npoints * 2,
                            offset=44 + nparts * 4).reshape(npoints, 2)
        for i in range(nparts):
            s = parts[i]
            e = parts[i + 1] if i + 1 < nparts else npoints
            if e - s >= 2:
                segs.append(pts[s:e])
    return segs

def load_geojson_segments(path):
    segs = []
    with open(path, "r", encoding="utf-8") as f:
        gj = json.load(f)
    for feat in gj["features"]:
        g = feat.get("geometry") or {}
        if g.get("type") == "LineString":
            segs.append(np.asarray(g["coordinates"], dtype=np.float64))
        elif g.get("type") == "MultiLineString":
            for part in g["coordinates"]:
                segs.append(np.asarray(part, dtype=np.float64))
    return segs

def geo_to_px(lon, lat, H, dtheta, N, lon0):
    """经纬度 -> 像素坐标(视线角均匀采样模型)。返回 (col, row, visible)"""
    lam = np.radians(np.asarray(lon, dtype=np.float64) - lon0)
    phi = np.radians(np.asarray(lat, dtype=np.float64))
    r = A_AXIS * (1 - E2) / np.sqrt(1 - E2 * np.sin(phi) ** 2)  # 地心距
    phic = np.arctan((1 - E2) * np.tan(phi))                    # 地心纬度
    x = r * np.cos(phic) * np.sin(lam)
    y = r * np.sin(phic)
    z = r * np.cos(phic) * np.cos(lam)      # z 轴指向星下点
    vis = np.cos(phic) * np.cos(lam) > (A_AXIS / H) * 0.999
    col = N / 2.0 + np.arctan2(x, H - z) / dtheta
    row = N / 2.0 - np.arctan2(y, H - z) / dtheta
    return col, row, vis

def _pil_segments(cols, rows, vis, max_jump=60, min_step=0.4):
    """投影结果 → 可见段坐标列表; 抽稀(<min_step px 的点跳过), 断开大跳段"""
    out, cur = [], []
    for i in range(len(cols)):
        if vis[i]:
            x, y = int(round(cols[i])), int(round(rows[i]))
            if cur:
                dx, dy = x - cur[-1][0], y - cur[-1][1]
                if dx * dx + dy * dy < min_step * min_step:
                    continue
                if abs(dx) > max_jump or abs(dy) > max_jump:   # 边缘大跳, 断段
                    if len(cur) >= 2:
                        out.append(cur)
                    cur = [(x, y)]
                    continue
            cur.append((x, y))
        elif len(cur) >= 2:
            out.append(cur)
            cur = []
    if len(cur) >= 2:
        out.append(cur)
    return out

def _draw_on_pil(d, cols, rows, vis, color, width=1):
    for sgm in _pil_segments(cols, rows, vis):
        d.line(sgm, fill=color, width=width)

def get_geom(path):
    with h5py.File(path, "r") as f:
        a = f.attrs
        H = float(np.asarray(a["NOMSatHeight"]).ravel()[0]) + A_AXIS
        dth = float(np.asarray(a["dSamplingAngle"]).ravel()[0]) * 1e-6
        lon0 = float(np.asarray(a["NOMCenterLon"]).ravel()[0])
    return H, dth, lon0

def add_map(rgb, H, dtheta, N, lon0):
    """海岸线(亮黄粗) + 国界(暗黄) + 10°经纬网(暗黄) + 赤道/中央经线(白)"""
    NET = (150, 135, 60)     # 经纬网
    COAST = (255, 225, 70)   # 海岸线
    BORDER = (215, 175, 95)  # 国界
    MAIN = (240, 240, 240)   # 赤道/中央经线
    img = Image.fromarray(rgb)
    d = ImageDraw.Draw(img)
    lats = np.arange(-89.0, 90.0, 1.0)
    lons = np.arange(-179.0, 180.0, 1.0)
    for lat in range(-80, 90, 10):
        c, r, vis = geo_to_px(lons, np.full_like(lons, float(lat)), H, dtheta, N, lon0)
        _draw_on_pil(d, c, r, vis, MAIN if lat == 0 else NET)
    for lon in range(-170, 190, 10):
        c, r, vis = geo_to_px(np.full_like(lats, float(lon)), lats, H, dtheta, N, lon0)
        _draw_on_pil(d, c, r, vis, MAIN if lon == round(lon0) else NET)
    shp = _data_path(MAP_FILES["coast_shp"])
    if shp:
        for seg in load_shp_polylines(shp):
            c, r, vis = geo_to_px(seg[:, 0], seg[:, 1], H, dtheta, N, lon0)
            _draw_on_pil(d, c, r, vis, COAST, width=3)
    else:
        gj = _data_path(MAP_FILES["coast_geojson"])
        if gj:
            print("!! 未找到 10m SHP, 回退 110m GeoJSON 海岸线")
            for seg in load_geojson_segments(gj):
                c, r, vis = geo_to_px(seg[:, 0], seg[:, 1], H, dtheta, N, lon0)
                _draw_on_pil(d, c, r, vis, COAST, width=3)
    bd = _data_path(MAP_FILES["border_shp"])
    if bd:
        for seg in load_shp_polylines(bd):
            c, r, vis = geo_to_px(seg[:, 0], seg[:, 1], H, dtheta, N, lon0)
            _draw_on_pil(d, c, r, vis, BORDER, width=2)
    return np.asarray(img)

# ---------------- IR 伪彩温标 (白=冷云顶/深对流, 蓝/黑=暖地表) ----------------
def colorize_ir(bt):
    t = [190, 215, 240, 270, 290, 320, 330]
    R = [255, 255, 255, 255,  60,  30,  15]
    G = [255, 255,  60, 230, 215,  90,  15]
    B = [255, 255,  50,  80, 230, 210,  30]
    x = np.clip(np.nan_to_num(bt, nan=330.0), t[0], t[-1])
    rgb = np.dstack([np.interp(x, t, ch) for ch in (R, G, B)])
    rgb[np.isnan(bt)] = 0.0
    return rgb.astype(np.uint8)

# ---------------- 附加图层: 字体 / 色标条 / 云检测 / 标点 ----------------
def _load_font(size=16):
    for name in ("simhei.ttf", "msyh.ttc", "arial.ttf"):
        p = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name)
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()

def add_colorbar(rgb, t_lo=190.0, t_hi=330.0):
    """右侧拼温度色标条: 色带(顶部冷白) + K/°C 双刻度"""
    h, w, _ = rgb.shape
    bar_w, pad = 14, 12
    panel_w = bar_w + 84
    canvas = Image.new("RGB", (w + panel_w, h), (0, 0, 0))
    canvas.paste(Image.fromarray(rgb), (0, 0))
    d = ImageDraw.Draw(canvas)
    font = _load_font(14)
    bar_h = int(h * 0.6)
    y0 = (h - bar_h) // 2
    grad = np.linspace(t_lo, t_hi, bar_h)
    col = colorize_ir(grad.reshape(-1, 1))  # (bar_h,1,3)
    bar = Image.fromarray(col.reshape(bar_h, 1, 3).repeat(bar_w, axis=1))
    canvas.paste(bar, (w + pad, y0))
    d.rectangle([w + pad, y0, w + pad + bar_w - 1, y0 + bar_h - 1],
                outline=(200, 200, 200))
    for t in range(200, 321, 20):
        yy = y0 + int((t - t_lo) / (t_hi - t_lo) * bar_h)
        yy = min(yy, y0 + bar_h - 2)
        d.line([(w + pad + bar_w, yy), (w + pad + bar_w + 5, yy)],
               fill=(220, 220, 220))
        d.text((w + pad + bar_w + 8, yy - 9), f"{t}K", font=font,
               fill=(230, 230, 230))
        d.text((w + pad + bar_w + 8, yy + 4), f"{t - 273}C", font=font,
               fill=(160, 160, 170))
    return np.asarray(canvas)

def overlay_cloud(rgb, mask):
    """云掩膜半透明白叠加 (灰度图用)"""
    img = rgb.astype(np.float32)
    img[mask] = img[mask] * 0.3 + 255.0 * 0.7
    return img.astype(np.uint8)

def cloud_edge(mask):
    """云区轮廓 (3x3 腐蚀差分)"""
    m = mask.astype(np.uint8)
    er = m.copy()
    er[1:-1, 1:-1] = (m[1:-1, 1:-1] & m[1:-1, 2:] & m[1:-1, :-2]
                      & m[2:, 1:-1] & m[:-2, 1:-1])
    return mask & ~er.astype(bool)

def overlay_cloud_outline(rgb, mask):
    """云区白色轮廓描边 (伪彩/真彩图用, 不搅浑底图颜色)"""
    img = rgb.copy()
    img[cloud_edge(mask)] = (255, 255, 255)
    return img

def compute_cloud(path, thresh=270.0):
    """CH_13(10.8um) 单通道阈值云检测"""
    with h5py.File(path, "r") as f:
        v13 = dn_phys(f["Data"]["NOMChannel13"],
                      f["Calibration"]["CALChannel13"])
    mask = v13 < thresh
    print(f"云检测: CH_13 BT<{thresh:.0f}K, 云像元占比 {mask.mean() * 100:.1f}%")
    print("  (单通道阈值法, 夜间低云/雾检测能力有限)")
    return mask

def draw_markers(img, markers, H, dtheta, N, lon0):
    """标点: 白描边色点 + 十字 + 名称 (img: PIL Image)"""
    d = ImageDraw.Draw(img)
    font = _load_font(19)
    w, h = img.size
    for name, lon, lat, color in markers:
        c, r, vis = geo_to_px(np.array([float(lon)]),
                              np.array([float(lat)]), H, dtheta, N, lon0)
        if not vis[0]:
            print(f"  标点 {name} 在圆盘外, 跳过")
            continue
        x, y = int(round(c[0])), int(round(r[0]))
        if not (0 <= x < w and 0 <= y < h):
            print(f"  标点 {name} 超出图像, 跳过")
            continue
        d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=tuple(color),
                  outline=(255, 255, 255), width=2)
        d.line([(x - 14, y), (x - 6, y)], fill=(255, 255, 255), width=2)
        d.line([(x + 6, y), (x + 14, y)], fill=(255, 255, 255), width=2)
        d.line([(x, y - 14), (x, y - 6)], fill=(255, 255, 255), width=2)
        d.line([(x, y + 6), (x, y + 14)], fill=(255, 255, 255), width=2)
        d.text((x + 10, y - 22), str(name), font=font, fill=tuple(color),
               stroke_width=2, stroke_fill=(0, 0, 0))
    return img

# ---------------- 标点持久化 ----------------
def markers_file():
    """标点文件 → %APPDATA%\\WeatherToolkit (安装到 Program Files 后 exe 目录只读)"""
    root = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                        "WeatherToolkit")
    try:
        os.makedirs(root, exist_ok=True)
    except Exception:
        pass
    legacy = (os.path.join(os.path.dirname(sys.executable), "fy4_markers.json")
              if getattr(sys, "frozen", False)
              else os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "fy4_markers.json"))
    target = os.path.join(root, "fy4_markers.json")
    if os.path.isfile(legacy) and not os.path.isfile(target):
        try:
            shutil.copyfile(legacy, target)      # 旧位置一次性迁移
        except Exception:
            pass
    return target

def load_markers():
    try:
        with open(markers_file(), "r", encoding="utf-8") as fh:
            m = json.load(fh)
        return [(x["name"], float(x["lon"]), float(x["lat"]),
                 tuple(x.get("color") or (255, 60, 60))) for x in m]
    except Exception:
        return []

def save_markers(markers):
    try:
        with open(markers_file(), "w", encoding="utf-8") as fh:
            json.dump([{"name": n, "lon": lo, "lat": la, "color": list(c)}
                       for n, lo, la, c in markers], fh,
                      ensure_ascii=False, indent=1)
    except Exception as e:
        print("!! 标点保存失败:", e)

# ---------------- 渲染主流程 (CLI / GUI 共用) ----------------
def channel_names(path):
    """静默列出文件中的图像通道名 (与 list_file 不同, 不打印)"""
    with h5py.File(path, "r") as f:
        if "Data" not in f:
            return []
        return sorted(k for k in f["Data"].keys() if k.startswith("NOMChannel"))

def prepare_context(path, do_cloud=False, do_map=False, markers=None):
    """一次性准备叠加要素上下文 (云掩膜/几何参数), 供多通道批量渲染复用"""
    ctx = {"cloud": None, "geom": None, "markers": markers}
    if do_map or markers:
        ctx["geom"] = get_geom(path)
    if do_cloud:
        ctx["cloud"] = compute_cloud(path)
    return ctx

def render_image(path, spec, ctx, do_color=False, do_bar=False):
    """渲染单通道 ('tc'=真彩色合成) 到内存。返回 (np.ndarray, meta dict)。

    叠加顺序硬约束: 云 -> 地理 -> 标点 -> 色标条(必须最后, 否则扩幅后 mask 尺寸不匹配)
    """
    if spec == "tc":
        return _render_tc(path, ctx)
    n = f"NOMChannel{int(spec):02d}"
    with h5py.File(path, "r") as f:
        if "Data" not in f or n not in f["Data"]:
            raise ValueError(f"文件无图像通道 {n}")
        v = dn_phys(f["Data"][n], f["Calibration"][cal_name(n)])
    kind = detect_kind(v)
    fin = v[np.isfinite(v)]
    info = (f"范围 {np.nanmin(fin):.1f}~{np.nanmax(fin):.1f}"
            if len(fin) else "空")
    do_map = ctx["geom"] is not None
    markers, cloud = ctx["markers"], ctx["cloud"]
    suffix = ""
    if kind == "IR" and (do_color or do_map):
        img = colorize_ir(v)
        suffix += "_color"
    else:
        img = render(v, kind)
        if do_map or cloud is not None or markers:
            img = np.dstack([img] * 3)
    N = v.shape[0]
    if cloud is not None:
        if kind == "IR" and (do_color or do_map):
            img = overlay_cloud_outline(img, cloud)  # 伪彩: 轮廓描边
        else:
            img = overlay_cloud(img, cloud)          # 灰度: 半透明涂白
    if do_map:
        H, dth, lon0 = ctx["geom"]
        img = add_map(img, H, dth, N, lon0)
        suffix += "_map"
    if markers:
        H, dth, lon0 = ctx["geom"]
        img = np.asarray(draw_markers(Image.fromarray(img), markers,
                                      H, dth, N, lon0))
    if kind == "IR" and do_color and do_bar:
        img = add_colorbar(img)      # 色标条最后拼, 否则 mask 尺寸不匹配
        suffix += "_bar"
    tail = ("_cloud" if cloud is not None else "") + ("_mk" if markers else "")
    meta = {"name": n, "kind": kind, "label": chan_label(n), "info": info,
            "suffix": suffix, "tail": tail,
            "size": [int(img.shape[1]), int(img.shape[0])]}
    return img, meta

def _render_tc(path, ctx):
    """真彩色合成 (CH_02 红 / 0.5*(CH_01+CH_03) 伪绿 / CH_01 蓝)"""
    names = channel_names(path)
    need = ["NOMChannel01", "NOMChannel02", "NOMChannel03"]
    miss = [x for x in need if x not in names]
    if miss:
        raise ValueError("真彩色需要 01/02/03 通道, 本文件缺: " + ",".join(miss))
    with h5py.File(path, "r") as f:
        rgb = {}
        for n in need:
            v = dn_phys(f["Data"][n], f["Calibration"][cal_name(n)])
            m = np.nanpercentile(v, 99.7)
            g = np.nan_to_num(np.clip(v / max(m, 1e-6), 0, 1), nan=0)
            rgb[n] = g ** 0.8
    R, G, B = (rgb["NOMChannel02"],
               0.5 * (rgb["NOMChannel01"] + rgb["NOMChannel03"]),
               rgb["NOMChannel01"])
    img = (np.dstack([R, G, B]) * 255).astype(np.uint8)
    cloud, markers = ctx["cloud"], ctx["markers"]
    if cloud is not None:
        img = overlay_cloud_outline(img, cloud)      # 真彩: 轮廓描边
    if ctx["geom"] is not None:
        H, dth, lon0 = ctx["geom"]
        img = add_map(img, H, dth, img.shape[0], lon0)
    if markers:
        H, dth, lon0 = ctx["geom"]
        img = np.asarray(draw_markers(Image.fromarray(img), markers,
                                      H, dth, img.shape[0], lon0))
    tail = ("_cloud" if cloud is not None else "") + ("_mk" if markers else "")
    meta = {"name": "truecolor", "kind": "TC", "label": "真彩色合成",
            "info": "", "suffix": "", "tail": tail,
            "size": [int(img.shape[1]), int(img.shape[0])]}
    return img, meta

def image_bytes(img, max_px=None):
    """np 图像 -> PNG 字节 (可选降采样, 供 GUI 预览)"""
    pi = Image.fromarray(np.ascontiguousarray(img))
    if max_px and max(pi.size) > max_px:
        pi.thumbnail((max_px, max_px), Image.LANCZOS)
    buf = io.BytesIO()
    pi.save(buf, "PNG")
    return buf.getvalue()

def save_rendered(outdir, base, img, meta):
    """按元数据拼输出文件名并落盘, 返回输出路径"""
    os.makedirs(outdir, exist_ok=True)
    if meta["name"] == "truecolor":
        out = os.path.join(outdir, f"{base}_truecolor{meta['tail']}.png")
    else:
        out = os.path.join(outdir,
                           f"{base}_{meta['name'].replace('NOMChannel', 'CH_')}"
                           f"{meta['suffix']}{meta['tail']}.png")
    if img.ndim == 3:
        _save_rgb(out, img)
    else:
        save_png(out, img)
    return out

def process(path, what, outdir, do_map=False, do_color=False, do_bar=False,
            do_cloud=False, markers=None):
    """CLI 兼容壳: 循环渲染 + 落盘"""
    names = channel_names(path)
    if what == "list":
        list_file(path)
        return
    if not names:
        print("!! 本文件没有图像数据组 (仅含导航/质检数据)。")
        return
    base = os.path.basename(path).split(".")[0]
    ctx = prepare_context(path, do_cloud, do_map, markers)
    if what == "tc":
        img, meta = render_image(path, "tc", ctx)
        out = save_rendered(outdir, base, img, meta)
        print("输出:", out)
        return
    todo = names if what == "all" else [f"NOMChannel{int(what):02d}"]
    for n in todo:
        if n not in names:
            print(f"通道 {n} 不存在。可用: {names}")
            sys.exit(1)
        img, meta = render_image(path, int(n[-2:]), ctx, do_color, do_bar)
        out = save_rendered(outdir, base, img, meta)
        print(f"{meta['label']} [{meta['kind']}] {meta['info']} -> {out}")

def main():
    if os.name == "nt":
        try:
            sys.stdout.reconfigure(encoding="gbk", errors="replace")
        except Exception:
            pass
    args = [a for a in sys.argv[1:]]
    do_map = "map" in args
    do_color = "color" in args
    do_bar = "bar" in args
    do_cloud = "cloud" in args
    do_mark = "mark" in args
    args = [a for a in args if a not in ("map", "color", "bar", "cloud", "mark")]
    if not args:
        print(__doc__)
        print("开关: map=地理叠加  color=IR伪彩  bar=温度色标条  "
              "cloud=云层检测  mark=位置标点(读 fy4_markers.json)")
        sys.exit(1)
    path = args[0]
    what = args[1] if len(args) > 1 else "list"
    outdir = args[2] if len(args) > 2 else default_outdir(path)
    markers = load_markers() if do_mark else None
    if do_mark and not markers:
        print("!! mark 开启但 fy4_markers.json 无标点")
    process(path, what, outdir, do_map, do_color, do_bar, do_cloud, markers)

def _save_rgb(path, img):
    h, w, _ = img.shape
    raw = b"".join(b"\x00" + img[i].tobytes() for i in range(h))
    def chunk(t, d):
        c = t + d
        return struct.pack(">I", len(d)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 6))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as fh:
        fh.write(png)

if __name__ == "__main__":
    main()
