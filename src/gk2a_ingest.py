# -*- coding: utf-8 -*-
"""GK-2A (Chollian-2A) LRIT 已解码图像接入模块

适配 SatDump 风格的接收产物目录:
  IMAGES/GK-2A/<观测时刻>/product.cbor        — 元数据 (定标查表 + geos 投影配置)
  IMAGES/GK-2A/<观测时刻>/GK2A_IR105_*.pgm    — 通道图像 (P5 PGM, DN)
  IMAGES/GK-2A/<观测时刻>/ami_rgb_*.pgm/jpg   — 预合成 RGB 产品

product.cbor 关键内容 (实测):
  bit_depth=8, instrument="ami", product_source="GK-2A", type="image"
  calibration={通道: [[DN, BT], ...]}          — DN→亮温/反照率 查表
  projection_cfg={type:"geos", lon0:128.2, altitude:35786023,
                  offset_x/y, scalar_x/y, width/height:2200}
    像素→米: x = offset_x + scalar_x*col, y = offset_y + scalar_y*row (星下点坐标系)
    本模块用 H·tan(视线角) 反演经纬度→像素, 实现地理叠加与标点
"""
import os
import re
import struct
import numpy as np
from PIL import Image, ImageDraw

import fy4_decode as fd

A_AXIS, E2 = fd.A_AXIS, fd.E2


# ---------------- CBOR 解析 ----------------
def _cbor_parse(data):
    i = 0

    def val():
        nonlocal i
        ib = data[i]
        i += 1
        mt, ai = ib >> 5, ib & 0x1F

        def uint(n):
            nonlocal i
            v = int.from_bytes(data[i:i + n], "big")
            i += n
            return v

        if mt == 7:
            if ai < 24:
                return {20: False, 21: True, 22: None}.get(ai, f"simple({ai})")
            if ai == 25:
                v = struct.unpack(">e", data[i:i + 2])[0]
                i += 2
                return v
            if ai == 26:
                v = struct.unpack(">f", data[i:i + 4])[0]
                i += 4
                return v
            if ai == 27:
                v = struct.unpack(">d", data[i:i + 8])[0]
                i += 8
                return v
            if ai == 24:
                return f"simple({uint(1)})"
        if ai < 24:
            n = ai
        elif ai == 24:
            n = uint(1)
        elif ai == 25:
            n = uint(2)
        elif ai == 26:
            n = uint(4)
        elif ai == 27:
            n = uint(8)
        else:
            raise ValueError(f"cbor ai={ai}")
        if mt == 0:
            return n
        if mt == 1:
            return -1 - n
        if mt == 2:
            b = data[i:i + n]
            i += n
            return b
        if mt == 3:
            b = data[i:i + n]
            i += n
            return b.decode("utf-8", "replace")
        if mt == 4:
            return [val() for _ in range(n)]
        if mt == 5:
            out = {}
            for _ in range(n):
                k = val()
                out[k] = val()
            return out
        if mt == 6:
            return val()
        raise ValueError(f"cbor mt={mt}")

    return val()


def find_cbor(path):
    c = os.path.join(os.path.dirname(path), "product.cbor")
    return c if os.path.isfile(c) else None


def load_product(path):
    """读取 PGM 图像 + 同目录 product.cbor → {dn, name, wave, lut, proj, sat, stamp}"""
    pi = Image.open(path)
    dn = np.asarray(pi)
    if dn.ndim == 3:                      # 预合成 RGB 产品 → 灰度降维供渲染参考
        dn = np.asarray(pi.convert("L"))
    prod = {"path": path, "dn": dn, "name": "", "wave": "", "lut": None,
            "proj": None, "sat": "GK-2A", "stamp": ""}
    cb_path = find_cbor(path)
    if cb_path:
        try:
            cb = _cbor_parse(open(cb_path, "rb").read())
            prod["cbor"] = cb
            prod["proj"] = cb.get("projection_cfg")
            base = os.path.basename(path)
            for im in cb.get("images") or []:
                if im.get("file") == base:
                    prod["name"] = im.get("name") or ""
            cal = cb.get("calibration") or {}
            key = prod["name"] if prod["name"] in cal else None
            if key:
                lut = np.full(256, np.nan)
                for pair in cal[key]:
                    if isinstance(pair, (list, tuple)) and len(pair) >= 2 \
                            and isinstance(pair[1], (int, float)) \
                            and pair[0] is not None and 0 <= int(pair[0]) < 256:
                        lut[int(pair[0])] = float(pair[1])
                prod["lut"] = lut
            wn = cal.get("wavenumbers") or cb.get("wavenumbers")
            if isinstance(wn, (list, tuple)) and wn \
                    and isinstance(wn[0], (int, float)) and wn[0] > 0:
                prod["wave"] = f"{10000.0 / wn[0]:.2f}".rstrip("0").rstrip(".")
        except Exception as e:
            print(f"!! product.cbor 解析失败: {e}")
    if not prod["name"]:
        m = re.match(r"GK2A_([A-Za-z0-9]+)_", os.path.basename(path))
        if m:
            prod["name"] = m.group(1)
    if not prod["wave"]:
        mw = re.match(r"IR(\d{3})", prod["name"] or "")
        if mw:
            prod["wave"] = f"{int(mw.group(1)) / 100:.2f}".rstrip("0").rstrip(".")
    m = re.search(r"(\d{8})T(\d{6})Z?", os.path.basename(path))
    if m:
        prod["stamp"] = f"{m.group(1)}_{m.group(2)[:4]}"
    return prod


def calibrated(prod):
    """DN → 物理量 (查表; 无定标表时返回原始 DN)"""
    dn = prod["dn"].astype(np.float64)
    if prod["lut"] is None:
        return dn
    lut = prod["lut"]
    out = np.full(dn.shape, np.nan)
    m = np.isfinite(dn) & (dn >= 0) & (dn < lut.size)
    out[m] = lut[dn[m].astype(int)]
    return out


def channel_catalog(path, info=None):
    """通道目录: cbor images[] + 当前选中文件兜底"""
    prod = load_product(path)
    cat, seen = [], set()
    cb_path = find_cbor(path)
    if cb_path:
        try:
            cb = _cbor_parse(open(cb_path, "rb").read())
            d = os.path.dirname(cb_path)
            for im in cb.get("images") or []:
                f = os.path.join(d, im.get("file") or "")
                if not f or f in seen or not os.path.isfile(f):
                    continue
                seen.add(f)
                wave = str(im.get("wave") or "")
                if not wave:                    # 从名称/文件名推断中心波长 (IR105→10.5μm)
                    mw = re.search(r"(IR|WV|SW|NR)(\d{3})",
                                   str(im.get("name") or "") + "_"
                                   + os.path.basename(f))
                    if mw:
                        wave = f"{int(mw.group(2)) / 10:.2f}".rstrip("0").rstrip(".")
                cat.append({"num": len(cat) + 1, "name": im.get("name") or "IMG",
                            "label": f"GK-2A {im.get('name')}", "file": f,
                            "wave": wave, "ir": bool(wave), "desc": "LRIT 已解码图像"})
        except Exception:
            pass
    if path not in seen:
        nm = prod["name"] or "IMG"
        cat.insert(0, {"num": 1, "name": nm, "label": f"GK-2A {nm}", "file": path,
                       "wave": prod["wave"], "ir": bool(prod["wave"]),
                       "desc": "LRIT 已解码图像"})
    for i, c in enumerate(cat):
        c["num"] = i + 1
    return cat


def _catalog_entry(path, spec):
    cat = channel_catalog(path)
    for c in cat:
        if c["num"] == int(spec) or c["name"] == str(spec):
            return c
    raise ValueError(f"通道 {spec} 不在目录中")


# ---------------- geos 投影反演 (地理叠加/标点) ----------------
def _proj_valid(proj):
    return bool(proj and proj.get("type") == "geos"
                and proj.get("scalar_x") and proj.get("scalar_y"))


def ll_to_px_gk2a(lon, lat, proj):
    """经纬度 → 像素: 视线角 θ = atan2(xg, H−zg), x = H·tan(θ) → col/row"""
    lon0 = proj.get("lon0") or 128.2
    H = A_AXIS + float(proj.get("altitude") or 35786023)
    lam = np.radians(np.asarray(lon, dtype=np.float64) - lon0)
    phi = np.radians(np.asarray(lat, dtype=np.float64))
    r = A_AXIS * (1 - E2) / np.sqrt(1 - E2 * np.sin(phi) ** 2)
    phic = np.arctan((1 - E2) * np.tan(phi))
    xg = r * np.cos(phic) * np.sin(lam)
    yg = r * np.sin(phic)
    zg = r * np.cos(phic) * np.cos(lam)
    vis = np.cos(phic) * np.cos(lam) > (A_AXIS / H) * 0.999
    with np.errstate(invalid="ignore", divide="ignore"):
        xm = H * np.tan(np.arctan2(xg, H - zg))
        ym = H * np.tan(np.arctan2(yg, H - zg))
    col = (xm - proj["offset_x"]) / proj["scalar_x"]
    row = (ym - proj["offset_y"]) / proj["scalar_y"]
    return col, row, vis


def _split_nan(pts):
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


def _project_points(lon, lat, proj):
    c, r, v = ll_to_px_gk2a(lon, lat, proj)
    h, w = 2200, 2200
    ok = v & (c >= -40) & (c <= w + 40) & (r >= -40) & (r <= h + 40)
    return np.column_stack([np.where(ok, c, np.nan), np.where(ok, r, np.nan)])


def add_map_gk2a(img, proj):
    """GK-2A 全圆盘地理叠加: 10° 经纬网 + 海岸线 + 国界"""
    pil = Image.fromarray(img)
    d = ImageDraw.Draw(pil)
    NET, COAST, BORDER = (150, 135, 60), (255, 225, 70), (215, 175, 95)
    lats = np.arange(-89.5, 90.0, 0.5)
    lons = np.arange(-179.5, 180.0, 0.5)
    for lat in range(-80, 90, 10):
        pts = _project_points(lons, np.full(lons.size, float(lat)), proj)
        for sgm in _split_nan(pts):
            d.line([tuple(p) for p in sgm],
                   fill=(240, 240, 240) if lat == 0 else NET, width=1)
    for lon in range(-170, 190, 10):
        pts = _project_points(np.full(lats.size, float(lon)), lats, proj)
        for sgm in _split_nan(pts):
            d.line([tuple(p) for p in sgm], fill=NET, width=1)
    shp = fd._data_path(fd.MAP_FILES["coast_shp"])
    if shp:
        for seg in fd.load_shp_polylines(shp):
            for sgm in _split_nan(_project_points(seg[:, 0], seg[:, 1], proj)):
                d.line([tuple(p) for p in sgm], fill=COAST, width=3)
    bd = fd._data_path(fd.MAP_FILES["border_shp"])
    if bd:
        for seg in fd.load_shp_polylines(bd):
            for sgm in _split_nan(_project_points(seg[:, 0], seg[:, 1], proj)):
                d.line([tuple(p) for p in sgm], fill=BORDER, width=2)
    return np.asarray(pil)


def draw_markers_gk2a(img, markers, proj):
    pi = Image.fromarray(img).convert("RGB") if img.ndim == 2 else Image.fromarray(img)
    d = ImageDraw.Draw(pi)
    w, h = pi.size
    for name, lon, lat, color in markers:
        pts = _project_points(np.array([float(lon)]), np.array([float(lat)]), proj)
        if pts.size == 0 or np.isnan(pts[0][0]):
            print(f"  标点 {name} 超出圆盘, 跳过")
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
def prepare_context(path, do_cloud=False, do_map=False, markers=None):
    prod = load_product(path)
    ctx = {"gk2a": prod, "proj": prod["proj"] if do_map or markers else None,
           "markers": markers, "cloud": None}
    if do_cloud:
        w = prod["wave"]
        if prod["lut"] is not None and w:
            try:
                bt = calibrated(prod)
                mask = bt < 270.0
                print(f"云检测: {prod['name']}[{w}um] BT<270K, "
                      f"云像元占比 {np.nanmean(mask) * 100:.1f}%")
                ctx["cloud"] = mask
            except Exception:
                pass
        else:
            print("!! GK-2A 无定标表或非红外通道, 云检测不可用")
    return ctx


def render_image(path, spec, ctx, do_color=False, do_bar=False):
    """渲染 GK-2A 通道 ('tc' 不支持)。叠加顺序: 云 -> 地理 -> 标点 -> 色标条"""
    if spec == "tc":
        raise ValueError("GK-2A LRIT 单通道图像不支持真彩色合成")
    prod = ctx.get("gk2a") or load_product(path)
    ent = _catalog_entry(path, spec)
    if os.path.abspath(ent["file"]) != os.path.abspath(prod["path"]):
        prod = load_product(ent["file"])
        ctx["gk2a"] = prod
    v = calibrated(prod)
    w = _wave_num(prod["wave"])
    kind = "IR" if (w is not None and 3.0 <= w <= 17.0) else "VIS"
    fin = v[np.isfinite(v)]
    info_s = (f"范围 {np.nanmin(fin):.1f}~{np.nanmax(fin):.1f}" if fin.size else "空")
    do_map = ctx.get("proj") is not None
    markers = ctx.get("markers")
    cloud = ctx.get("cloud")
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
        out = add_map_gk2a(out, ctx["proj"])
        suffix += "_map"
    if markers:
        out = draw_markers_gk2a(out, markers, ctx["proj"])
    if kind == "IR" and do_color and do_bar:
        out = fd.add_colorbar(out)
        suffix += "_bar"
    tail = ("_cloud" if cloud is not None else "") + ("_mk" if markers else "")
    meta = {"name": prod["name"] or ent["name"], "kind": kind,
            "label": f"GK-2A {prod['name'] or ent['name']}"
                     + (f"[{prod['wave']}um]" if prod["wave"] else ""),
            "info": info_s, "suffix": suffix, "tail": tail,
            "size": [int(out.shape[1]), int(out.shape[0])]}
    return out, meta


def _wave_num(wave):
    try:
        return float(re.match(r"[\d.]+", str(wave)).group())
    except Exception:
        return None


def default_outdir(path, root):
    prod = load_product(path)
    return os.path.join(root, prod["sat"], prod["stamp"] or "UNKNOWN")
