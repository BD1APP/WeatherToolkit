# -*- coding: utf-8 -*-
"""FY-3 MERSI L1 轨道数据解码器 (FY-3C/D/E MERSI / MERSI-II, NSMC 归档 L1 HDF)

数据布局 (依据 NSMC《FY-3D 中分辨率光谱成像仪 L1 数据》格式文档, 自省式解析):
  EV_250_Aggr.1KM_RefSB    uint16 [4, N, M]  波段 1~4
  EV_1KM_RefSB             uint16 [15,N, M]  波段 5~19
  EV_1KM_Emissive          uint16 [4, N, M]  波段 20~23 (辐射值 -> 亮温)
  EV_250_Aggr.1KM_Emissive uint16 [2, N, M]  波段 24~25
  250M 产品为独立数据集 (EV_250_RefSB_b1 ...)
  定标: 数据集属性 Slope/Intercept (value = DN*Slope + Intercept), FillValue 65535/65533
  亮温: 辐射值经 Planck 反演 (中心波长取全局属性 Effect_Center_WaveLength),
        若存在 TBB_Trans_Coefficient_A/B 则按 TBB = A*BT + B 修正
  几何: Latitude/Longitude 数据集 (每 5 像元, 如 [400,409]); 可由伴随 GEO 文件补齐
  全局属性与 FY-4 同约定: Satellite Name / Sensor Name / Observing Beginning Date|Time

自省策略: 枚举全部 EV_ 数据集, 由 band_name 属性解析波段号, 兼容 FY-3C/E 命名差异。
HRPT 原始流: 仅实现帧同步与帧统计解析层, 图像重组待真实样例验证 (实验性)。
"""
import os
import re
import numpy as np
import h5py
from PIL import Image, ImageDraw

import fy4_decode as fd

C1 = 1.191042972e-16      # W·m², Planck 常数 (ν 用 m⁻¹, 辐射 W/(m²·sr·m⁻¹))
C2 = 1.43877687e-2        # m·K
FILLS = (65535, 65533)


# ---------------- 波段目录 (自省) ----------------
def _parse_band_names(attr, ds_name):
    """由 band_name 属性 / 数据集名解析波段号列表"""
    nums = []
    if attr:
        txt = str(attr)
        for m in re.finditer(r"(\d+)\s*-\s*(\d+)", txt):
            nums.extend(range(int(m.group(1)), int(m.group(2)) + 1))
        for m in re.finditer(r"(?<![\d-])(\d+)(?![\d-])", txt):
            nums.append(int(m.group(1)))
    if not nums:
        m = re.search(r"_b(\d+)$", ds_name)
        if m:
            nums = [int(m.group(1))]
    return nums


def _is_radiance(ds):
    units = str(ds.attrs.get("units") or "")
    return ("mW" in units) or ("radiance" in units.lower())


def _attr_str(attrs, name):
    try:
        v = attrs.get(name)
        if v is None:
            return ""
        if isinstance(v, bytes):
            return v.decode(errors="replace").strip()
        return str(np.asarray(v).ravel()[0]).strip()
    except Exception:
        return ""


def scan_bands(path, geo_file=None):
    """枚举观测文件 (及可选几何文件) 中的全部 EV_ 波段。
    返回 (bands, (lat_ref, lon_ref));
    band = {num, name, ds_path, idx, wave, radiance, shape}"""
    bands, lat_ref, lon_ref = [], None, None

    def visit_file(h5path):
        nonlocal lat_ref, lon_ref
        with h5py.File(h5path, "r") as f:
            waves = None
            for key in f.attrs.keys():
                if "Center_WaveLength" in key:
                    try:
                        waves = np.asarray(f.attrs[key], np.float32).ravel()
                    except Exception:
                        pass
                    break

            def visit(name, obj):
                nonlocal lat_ref, lon_ref
                if not isinstance(obj, h5py.Dataset) or obj.ndim < 2:
                    return
                base = name.rsplit("/", 1)[-1]
                if re.search(r"latitude", base, re.I):
                    lat_ref = (h5path, name)
                    return
                if re.search(r"longitude", base, re.I):
                    lon_ref = (h5path, name)
                    return
                if "EV_" not in base or "Cal" in base or "LUT" in base:
                    return
                nums = _parse_band_names(obj.attrs.get("band_name"), base)
                if not nums:
                    return
                nb = obj.shape[0]
                if obj.ndim == 3 and nb > 1:
                    pairs = list(enumerate(nums[:nb]))
                else:
                    pairs = [(0, nums[0])]
                for idx, num in pairs:
                    wave = ""
                    if waves is not None and 1 <= num <= waves.size:
                        w = float(waves[num - 1])
                        if 0.1 < w < 20:
                            wave = f"{w:.3f}".rstrip("0").rstrip(".")
                    bands.append({"num": int(num), "name": f"CH_{num:02d}",
                                  "ds_path": (h5path, name), "idx": idx,
                                  "wave": wave, "radiance": _is_radiance(obj),
                                  "shape": [int(obj.shape[-2]), int(obj.shape[-1])]})
            f.visititems(visit)

    visit_file(path)
    if geo_file and os.path.isfile(geo_file):
        visit_file(geo_file)
    bands.sort(key=lambda b: b["num"])
    best = {}
    for b in bands:                    # 同波段多产品并存时取像元数更多 (分辨率高) 者
        cur = best.get(b["num"])
        if cur is None or b["shape"][1] > cur["shape"][1]:
            best[b["num"]] = b
    return [best[k] for k in sorted(best)], (lat_ref, lon_ref)


def channel_catalog(path, info=None):
    bands, _ = scan_bands(path)
    out = []
    for b in bands:
        w = b["wave"]
        try:
            ir = (w and float(re.match(r"[\d.]+", w).group()) >= 3.0) or b["radiance"]
        except Exception:
            ir = b["radiance"]
        out.append({"num": b["num"], "name": b["name"], "label": b["name"],
                    "wave": w,
                    "desc": "辐射值->亮温" if b["radiance"] else "反射/辐射 DN",
                    "ir": bool(ir)})
    return out


def _wave_of(b):
    try:
        return float(re.match(r"[\d.]+", str(b["wave"])).group())
    except Exception:
        return None


def _is_thermal(b):
    """发射波段且波长在热红外区间才按亮温处理
    (FY-3H 250M 产品的 b24/25 为 1.38/1.64μm 辐射值, 属 NIR, 不能套 Planck)"""
    if not b["radiance"]:
        return False
    w = _wave_of(b)
    return w is not None and 3.0 <= w <= 17.0


def _closest_band(bands, target, exclude=()):
    best, bestd = None, 1e9
    for b in bands:
        if b["num"] in exclude:
            continue
        w = _wave_of(b)
        if w is not None and abs(w - target) < bestd:
            best, bestd = b, abs(w - target)
    return best, bestd


def _ir_window_band(bands):
    for b in bands:
        w = _wave_of(b)
        if w is not None and 10.0 <= w <= 12.5 and _is_thermal(b):
            return b
    return None


# ---------------- 波段读取与定标 ----------------
def _read_band(band):
    """读取单波段 DN -> 物理值 (value = DN*Slope + Intercept), 填充值置 NaN"""
    path, name = band["ds_path"]
    with h5py.File(path, "r") as f:
        ds = f[name]
        dn = ds[band["idx"], :, :] if ds.ndim == 3 else ds[:, :]
        a = dict(ds.attrs)
    slope, inter = 1.0, 0.0
    for k_s, k_i in (("Slope", "Intercept"), ("scales", "offsets")):
        if k_s in a:
            try:
                slope = float(np.asarray(a[k_s]).ravel()[band["idx"]])
                inter = float(np.asarray(a[k_i]).ravel()[band["idx"]])
                break
            except Exception:
                pass
    v = dn.astype(np.float32) * slope + inter
    for fill in FILLS:
        v[dn == fill] = np.nan
    return v


def _tbb_coeffs(path):
    try:
        with h5py.File(path, "r") as f:
            if "TBB_Trans_Coefficient_A" in f.attrs:
                a = np.asarray(f.attrs["TBB_Trans_Coefficient_A"], np.float32).ravel()
                b = np.asarray(f.attrs["TBB_Trans_Coefficient_B"], np.float32).ravel()
                return a, b
    except Exception:
        pass
    return None, None


def band_to_bt(band, v, obs_path):
    """辐射值 -> 亮温(K): Planck 反演 + 可选 TBB 线性修正"""
    if not band["radiance"] or band["wave"] == "":
        return v
    nu = 1e6 / float(band["wave"])                  # m⁻¹
    with np.errstate(divide="ignore", invalid="ignore"):
        l_w = v * 1e-5      # mW/(m²·sr·cm⁻¹) -> W/(m²·sr·m⁻¹)
        bt = C2 * nu / np.log1p(C1 * nu ** 3 / l_w)
    A, B = _tbb_coeffs(obs_path)
    if A is not None and A.size >= band["num"]:
        bt2 = A[band["num"] - 1] * bt + B[band["num"] - 1]
        fin2 = bt2[np.isfinite(bt2)]
        if fin2.size and 100 < np.median(fin2) < 400:
            bt = bt2
    return bt


# ---------------- 云检测 ----------------
def compute_cloud(path, thresh=270.0):
    """IR 窗波段亮温阈值云检测"""
    bands, _ = scan_bands(path)
    b = _ir_window_band(bands)
    if b is None:
        print("!! 无 10~12.5um 红外窗波段, 云检测不可用")
        return None
    bt = band_to_bt(b, _read_band(b), path)
    fin = bt[np.isfinite(bt)]
    if not fin.size:
        print(f"!! {b['name']} 亮温定标失败, 云检测不可用")
        return None
    mask = bt < thresh
    print(f"云检测: {b['name']}[{b['wave']}um] BT<{thresh:.0f}K, "
          f"云像元占比 {np.nanmean(mask) * 100:.1f}%")
    return mask


# ---------------- 几何格网与刈幅最近邻反查 ----------------
def _geo_grid(path, geo_file=None):
    """读取经纬度格网 (每 5 像元), 预计算两段式反查结构:
    粗格网 (降采样) 最近邻 -> 全格网邻域精化, 兼顾精度与内存"""
    _, (lat_ref, lon_ref) = scan_bands(path, geo_file)
    if not (lat_ref and lon_ref):
        return None
    try:
        with h5py.File(lat_ref[0], "r") as f:
            lat = np.asarray(f[lat_ref[1]], np.float64)
        with h5py.File(lon_ref[0], "r") as f:
            lon = np.asarray(f[lon_ref[1]], np.float64)
    except Exception:
        return None
    if lat.shape != lon.shape or lat.size < 100:
        return None
    bad = (~np.isfinite(lat) | ~np.isfinite(lon)
           | (np.abs(lat) > 90) | (np.abs(lon) > 180))
    lat[bad] = np.nan
    lon[bad] = np.nan
    R, C = lat.shape
    stride = max(1, int(np.ceil(np.sqrt(R * C / 40000))))
    clat = lat[::stride, ::stride]
    clon = lon[::stride, ::stride]
    ok = np.isfinite(clat) & np.isfinite(clon)
    gy, gx = np.nonzero(ok)
    if gy.size < 100:
        return None
    glon, glat = clon[gy, gx], clat[gy, gx]
    lat_mean = float(np.nanmean(glat))
    scale_x = max(np.cos(np.radians(lat_mean)), 0.2)
    with np.errstate(invalid="ignore"):
        dlat = float(np.nanmedian(np.abs(np.diff(lat, axis=0))))
        dlon = float(np.nanmedian(np.abs(np.diff(lon, axis=1)))) * scale_x
    return {"lat2d": lat, "lon2d": lon, "stride": stride,
            "glon": glon, "glat": glat, "gx": gx, "gy": gy,
            "scale_x": scale_x,
            "thresh": 1.5 * max(dlat, dlon, 1e-6),
            "lon_lo": float(np.min(glon)), "lon_hi": float(np.max(glon)),
            "lat_lo": float(np.min(glat)), "lat_hi": float(np.max(glat)),
            "src": (lat_ref, lon_ref)}


def ll_to_px(pts_lon, pts_lat, geo):
    """经纬度 -> 像素坐标 (两段式: 粗格网最近邻 -> 全格网邻域精化)。
    返回 (col, row, visible); 定位误差 ~ 全格网点间隔 (每 5 像元)"""
    glon, glat = geo["glon"], geo["glat"]
    lat2d, lon2d = geo["lat2d"], geo["lon2d"]
    stride = geo["stride"]
    R, C = lat2d.shape
    pts_lon = np.asarray(pts_lon, np.float64)
    pts_lat = np.asarray(pts_lat, np.float64)
    pad = geo["thresh"] * stride + 1.0
    inside = ((pts_lon >= geo["lon_lo"] - pad) & (pts_lon <= geo["lon_hi"] + pad)
              & (pts_lat >= geo["lat_lo"] - pad) & (pts_lat <= geo["lat_hi"] + pad))
    idx = np.nonzero(inside)[0]
    px = np.full(pts_lon.shape, -1.0)
    py = np.full(pts_lat.shape, -1.0)
    vis = np.zeros(pts_lon.shape, bool)
    if idx.size == 0:
        return px, py, vis
    off = np.arange(-2 * stride, 2 * stride + 1)
    chunk = 512
    for s in range(0, idx.size, chunk):
        ii = idx[s:s + chunk]
        # 粗定位
        dx = (pts_lon[ii][:, None] - glon[None, :]) * geo["scale_x"]
        dy = pts_lat[ii][:, None] - glat[None, :]
        j = np.argmin(dx * dx + dy * dy, axis=1)
        r0 = np.clip(geo["gy"][j] * stride, 0, R - 1)
        c0 = np.clip(geo["gx"][j] * stride, 0, C - 1)
        # 精化: 全格网 (±2*stride) 邻域
        rows = np.clip(r0[:, None] + off[None, :], 0, R - 1)
        cols = np.clip(c0[:, None] + off[None, :], 0, C - 1)
        lat_w = lat2d[rows[:, :, None], cols[:, None, :]]
        lon_w = lon2d[rows[:, :, None], cols[:, None, :]]
        ddx = (pts_lon[ii][:, None, None] - lon_w) * geo["scale_x"]
        ddy = pts_lat[ii][:, None, None] - lat_w
        d2 = (ddx * ddx + ddy * ddy).reshape(ii.size, -1)
        Wc = cols.shape[1]
        n_any = np.isfinite(d2).any(axis=1)
        jf = np.full(ii.size, -1, np.int64)
        jf[n_any] = np.nanargmin(d2[n_any], axis=1)
        dmin = np.full(ii.size, np.inf)
        dmin[n_any] = d2[n_any][np.arange(int(n_any.sum())), jf[n_any]]
        good = (jf >= 0) & np.isfinite(dmin) & (np.sqrt(dmin) <= geo["thresh"])
        sel = ii[good]
        gsel = np.nonzero(good)[0]
        px[sel] = cols[gsel, jf[good] % Wc]
        py[sel] = rows[gsel, jf[good] // Wc]
        vis[sel] = True
    return px, py, vis


def _split_nan(pts):
    """(N,2) 点列 (可见点 + NaN 断点) -> 线段列表"""
    segs, cur = [], []
    for p in pts:
        if np.isnan(p[0]) or np.isnan(p[1]):
            if len(cur) >= 2:
                segs.append(np.array(cur))
            cur = []
        else:
            cur.append((float(p[0]), float(p[1])))
    if len(cur) >= 2:
        segs.append(np.array(cur))
    return segs


def _project_points(lon, lat, geo):
    """点列投影为 (N,2) 点列 (圆盘外/超出阈值处置 NaN)"""
    c, r, v = ll_to_px(lon, lat, geo)
    if c is None or c.size == 0:
        return np.zeros((0, 2))
    return np.column_stack([np.where(v, c, np.nan), np.where(v, r, np.nan)])


def add_map_fy3(img, geo):
    """FY-3 刈幅地理叠加: 10° 经纬网 + 赤道 + 海岸线 + 国界 (逐像素经纬度配准, 近似)"""
    pil = Image.fromarray(img)
    d = ImageDraw.Draw(pil)
    NET, COAST, BORDER, MAIN = (150, 135, 60), (255, 225, 70), (215, 175, 95), (240, 240, 240)
    lon_lo, lon_hi = geo["lon_lo"], geo["lon_hi"]
    lat_lo, lat_hi = geo["lat_lo"], geo["lat_hi"]
    lats = np.arange(-89.5, 90.0, 0.5)
    lons = np.arange(-179.5, 180.0, 0.5)
    for lat in np.arange(np.floor(lat_lo / 10) * 10, lat_hi + 1, 10.0):
        lat = float(lat)
        m = (lons >= lon_lo - 1) & (lons <= lon_hi + 1)
        pts = _project_points(lons[m], np.full(int(m.sum()), lat), geo)
        color = MAIN if abs(lat) < 1e-9 else NET
        for sgm in _split_nan(pts):
            d.line([tuple(p) for p in sgm], fill=color, width=1)
    for lon in np.arange(np.floor(lon_lo / 10) * 10, lon_hi + 1, 10.0):
        lon = float(lon)
        m = (lats >= lat_lo - 1) & (lats <= lat_hi + 1)
        pts = _project_points(np.full(int(m.sum()), lon), lats[m], geo)
        for sgm in _split_nan(pts):
            d.line([tuple(p) for p in sgm], fill=NET, width=1)
    shp = fd._data_path(fd.MAP_FILES["coast_shp"])
    if shp:
        for seg in fd.load_shp_polylines(shp):
            for sgm in _split_nan(_project_points(seg[:, 0], seg[:, 1], geo)):
                d.line([tuple(p) for p in sgm], fill=COAST, width=3)
    bd = fd._data_path(fd.MAP_FILES["border_shp"])
    if bd:
        for seg in fd.load_shp_polylines(bd):
            for sgm in _split_nan(_project_points(seg[:, 0], seg[:, 1], geo)):
                d.line([tuple(p) for p in sgm], fill=BORDER, width=2)
    return np.asarray(pil)


def draw_markers_fy3(img, markers, geo):
    """FY-3 刈幅标点 (复用 AGRI 标点画法)"""
    pi = Image.fromarray(img).convert("RGB") if img.ndim == 2 else Image.fromarray(img)
    d = ImageDraw.Draw(pi)
    w, h = pi.size
    for name, lon, lat, color in markers:
        pts = _project_points(np.array([float(lon)]), np.array([float(lat)]), geo)
        if pts.size == 0 or np.isnan(pts[0][0]):
            print(f"  标点 {name} 超出刈幅, 跳过")
            continue
        x, y = int(round(pts[0][0])), int(round(pts[0][1]))
        if not (0 <= x < w and 0 <= y < h):
            continue
        d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=tuple(color),
                  outline=(255, 255, 255), width=2)
        d.text((x + 10, y - 22), str(name), font=fd._load_font(19),
               fill=tuple(color), stroke_width=2, stroke_fill=(0, 0, 0))
    return np.asarray(pi)


# ---------------- 渲染 (对齐 fy4_decode.render_image 形态) ----------------
def prepare_context(path, do_cloud=False, do_map=False, markers=None,
                    geo_file=None):
    """FY-3 渲染上下文: 波段目录 + 几何格网 + 可选云掩膜"""
    bands, _ = scan_bands(path, geo_file)
    ctx = {"bands": bands, "geo": None, "markers": markers, "cloud": None}
    if do_map or markers:
        geo = _geo_grid(path, geo_file)
        if geo is None:
            print("!! 未找到经纬度数据集, 地理叠加不可用 (可尝试指定伴随 GEO 文件)")
        ctx["geo"] = geo
    if do_cloud:
        ctx["cloud"] = compute_cloud(path)
    return ctx


def render_image(path, spec, ctx, do_color=False, do_bar=False):
    """渲染 FY-3 波段 ('tc'=真彩色) 到内存。返回 (np.ndarray, meta)"""
    if spec == "tc":
        return _render_tc(path, ctx)
    bands = ctx.get("bands") or scan_bands(path)[0]
    b = next((x for x in bands if x["num"] == int(spec)), None)
    if b is None:
        raise ValueError(f"波段 CH_{int(spec):02d} 不在本文件中")
    v = _read_band(b)
    kind = "IR" if _is_thermal(b) else "VIS"
    if kind == "IR":
        bt = band_to_bt(b, v, path)
        if np.isfinite(bt).any():
            v = bt
        else:
            kind = "VIS"
    fin = v[np.isfinite(v)]
    info_s = (f"范围 {np.nanmin(fin):.1f}~{np.nanmax(fin):.1f}" if fin.size else "空")
    do_map = ctx.get("geo") is not None
    markers, cloud = ctx.get("markers"), ctx.get("cloud")
    suffix = ""
    if kind == "IR" and (do_color or do_map):
        out = fd.colorize_ir(v)
        suffix += "_color"
    else:
        out = fd.render(v, kind)
        if do_map or cloud is not None or markers:
            out = np.dstack([out] * 3)
    if cloud is not None:
        if kind == "IR" and (do_color or do_map):
            out = fd.overlay_cloud_outline(out, cloud)
        else:
            out = fd.overlay_cloud(out, cloud)
    if do_map:
        out = add_map_fy3(out, ctx["geo"])
        suffix += "_map"
    if markers:
        out = draw_markers_fy3(out, markers, ctx["geo"])
    if kind == "IR" and do_color and do_bar:
        out = fd.add_colorbar(out)
        suffix += "_bar"
    tail = ("_cloud" if cloud is not None else "") + ("_mk" if markers else "")
    meta = {"name": b["name"], "kind": kind,
            "label": f"FY-3 {b['name']}" + (f"[{b['wave']}um]" if b["wave"] else ""),
            "info": info_s, "suffix": suffix, "tail": tail,
            "size": [int(out.shape[1]), int(out.shape[0])]}
    return out, meta


def _render_tc(path, ctx):
    """真彩色 (波长自适应): R≈0.65μm, B≈0.47μm,
    G 优先 0.55μm 实波段 (FY-3H MERSI-III), 否则伪绿 0.5*(B+R) (MERSI-II)"""
    bands = ctx.get("bands") or scan_bands(path)[0]
    b_r, d_r = _closest_band(bands, 0.65)
    b_b, d_b = _closest_band(bands, 0.47)
    if b_r is None or b_b is None or d_r > 0.1 or d_b > 0.1:
        raise ValueError("真彩色需要 0.47/0.65μm 附近的波段, 本文件缺")
    b_g, d_g = _closest_band(bands, 0.55,
                             exclude=(b_r["num"], b_b["num"]))
    use_real_green = b_g is not None and d_g <= 0.1
    need = {b_r["num"], b_b["num"]} | ({b_g["num"]} if use_real_green else set())
    vals = {}
    for num in need:
        b = next(x for x in bands if x["num"] == num)
        v = _read_band(b)
        m = np.nanpercentile(v, 99.7)
        vals[num] = np.nan_to_num(np.clip(v / max(m, 1e-6), 0, 1), nan=0) ** 0.8
    R = vals[b_r["num"]]
    B = vals[b_b["num"]]
    G = vals[b_g["num"]] if use_real_green else 0.5 * (B + R)
    img = (np.dstack([R, G, B]) * 255).astype(np.uint8)
    cloud, markers = ctx.get("cloud"), ctx.get("markers")
    if cloud is not None:
        img = fd.overlay_cloud_outline(img, cloud)
    if ctx.get("geo") is not None:
        img = add_map_fy3(img, ctx["geo"])
    if markers:
        img = draw_markers_fy3(img, markers, ctx["geo"])
    tail = ("_cloud" if cloud is not None else "") + ("_mk" if markers else "")
    meta = {"name": "truecolor", "kind": "TC", "label": "真彩色合成",
            "info": "", "suffix": "", "tail": tail,
            "size": [int(img.shape[1]), int(img.shape[0])]}
    return img, meta


def default_outdir(path, root):
    info = detect_extra(path)
    return os.path.join(root, info["sat"] or "FY3", info["stamp"] or "UNKNOWN")


def detect_extra(path):
    """供 sat_registry 调用的 FY-3 补充识别 (卫星号/观测时间)"""
    base = os.path.basename(path)
    sat, stamp = "", ""
    try:
        with h5py.File(path, "r") as f:
            sat = _attr_str(f.attrs, "Satellite Name")
            date = _attr_str(f.attrs, "Observing Beginning Date")
            tim = _attr_str(f.attrs, "Observing Beginning Time")
            stamp = (date.replace("-", "") if date else "")
            if tim:
                stamp += "_" + tim[:5].replace(":", "")
    except Exception:
        pass
    m = re.match(r"(FY3[A-Z]?)", base.upper())
    if not sat and m:
        sat = m.group(1)
    if not stamp:
        m = re.search(r"[_-](\d{8})[_-](\d{4,6})[_-]", base)
        if m:
            stamp = f"{m.group(1)}_{m.group(2)[:4]}"
    return {"sat": sat.replace("FY-3", "FY3"), "stamp": stamp}


# ---------------- HRPT 原始流 (实验性: 帧同步 + 统计) ----------------
HRPT_ASM = bytes([0x1A, 0xCF, 0xFC, 0x1D])   # CADU 附加同步字
HRPT_FRAME = 1024


def probe_hrpt(path):
    """HRPT 探测: 统计 CADU 帧同步字 (仅解析层, 图像重组待样例验证)"""
    try:
        frames = 0
        with open(path, "rb") as fh:
            prev_tail = b""
            while True:
                buf = fh.read(8 << 20)
                if not buf:
                    break
                blob = prev_tail + buf
                frames += blob.count(HRPT_ASM)
                prev_tail = buf[-4:]
    except Exception as e:
        return {"ok": False, "msg": str(e)}
    if frames < 8:
        return {"ok": False, "msg": "未找到 CADU 帧同步字 (1ACFFC1D)"}
    return {"ok": True, "frames": frames,
            "est_mb": round(frames * HRPT_FRAME / 1e6, 1),
            "msg": (f"检测到 {frames} 个 CADU 帧 "
                    "(实验性解析层, 图像重组待样例验证)")}
