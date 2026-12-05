# -*- coding: utf-8 -*-
"""多图层叠加: 全球等经纬拉平投影

把 GEO 圆盘 (FY-4/FY-2/GK-2A) 经各卫星正向投影公式反查全球网格像元,
最近邻采样展平为矩形世界图; 极轨 granule (FY-3) 由导航经纬度插值后
散点涂写为瓦片。输出 RGBA 图 + 经纬包围盒, 前端按包围盒绝对定位叠层。

坐标约定: MAP_W×MAP_H 画布, x=(lon+180)/360·W, y=(90−lat)/180·H
"""
import numpy as np
from PIL import Image, ImageDraw

import fy4_decode as fd

MAP_W, MAP_H = 2048, 1024

# 全球每像元经纬度 (模块级共享, 2M 点)
_LONS_1D = -180.0 + (np.arange(MAP_W) + 0.5) * 360.0 / MAP_W
_LATS_1D = 90.0 - (np.arange(MAP_H) + 0.5) * 180.0 / MAP_H
LON_GRID, LAT_GRID = np.meshgrid(_LONS_1D, _LATS_1D)

# 线性地图坐标下经纬网步长(px)
_GX = 360.0 / MAP_W * 10.0     # 10° 经度步长像素
_GY = 180.0 / MAP_H * 10.0

COAST, BORDER, NET = (255, 225, 70), (215, 175, 95), (150, 135, 60)


def lonlat_to_map_px(lon, lat):
    """经纬度 → 地图像素 (连续坐标)"""
    x = (np.asarray(lon, np.float64) + 180.0) / 360.0 * MAP_W
    y = (90.0 - np.asarray(lat, np.float64)) / 180.0 * MAP_H
    return x, y


def _bounds_of(lon_v, lat_v):
    if lon_v.size == 0:
        return None
    return {"lon0": float(np.min(lon_v)), "lon1": float(np.max(lon_v)),
            "lat0": float(np.min(lat_v)), "lat1": float(np.max(lat_v))}


def _render_disk(kind, path, spec, mode, ctx):
    """无叠加渲染圆盘图 (渲染 ctx 移除几何键), 返回 (img, meta)"""
    rc = dict(ctx)
    rc["geom"] = None
    rc["geom_fy2"] = None
    rc["proj"] = None
    rc["geo"] = None
    if kind == "FY4":
        return fd.render_image(path, spec, rc, do_color=(mode == "ir_color"))
    if kind == "FY2":
        import fy2_svisr as f2
        return f2.render_image(path, spec, rc, do_color=(mode == "ir_color"))
    if kind == "GK2A":
        import gk2a_ingest as gk
        return gk.render_image(path, spec, rc, do_color=(mode == "ir_color"))
    if kind == "FY3":
        import fy3_mersi as f3
        return f3.render_image(path, spec, rc, do_color=(mode == "ir_color"))
    raise ValueError(f"未知数据源类型 {kind}")


def _sample(img, col, row, ok):
    """按 (col,row) 采样圆盘图 → MAP 画布 RGBA + 有效经纬 bounds"""
    h, w = img.shape[:2]
    ok = ok & (col >= -0.5) & (col <= w - 0.5) & (row >= -0.5) & (row <= h - 0.5)
    ci = np.clip(np.round(col), 0, w - 1).astype(np.int64)
    ri = np.clip(np.round(row), 0, h - 1).astype(np.int64)
    if img.ndim == 2:
        rgb = np.dstack([img] * 3)
    else:
        rgb = img
    out = np.zeros((MAP_H, MAP_W, 4), np.uint8)
    flat = out.reshape(-1, 4)
    idx = np.nonzero(ok.ravel())[0]
    if idx.size:
        flat[idx] = np.column_stack([
            rgb[ri.ravel()[idx], ci.ravel()[idx]],
            np.full(idx.size, 255, np.uint8)])
    lon_v = LON_GRID[ok]
    lat_v = LAT_GRID[ok]
    return out, _bounds_of(lon_v, lat_v)


_SS = 2          # 图层局部超采样倍率 (相对全球 2048 画布, 提升预览/导出清晰度)


def _wrap_lon(lon_grid, lon0):
    """经度卷绕到星下点 ±180° (避免全球网格采样到错误盘内容)"""
    return ((lon_grid - lon0 + 180.0) % 360.0 - 180.0) + lon0


def _disk_proj(kind, path, ctx, meta, N):
    """返回 (投影闭包 proj(lon,lat)->(col,row,vis), lon0)。N = 盘图行数"""
    if kind == "FY4":
        geom = ctx.get("geom") or fd.get_geom(path)
        H, dth, lon0 = geom
        return (lambda lon, lat: fd.geo_to_px(lon, lat, H, dth, N, lon0)), lon0
    if kind == "FY2":
        import fy2_svisr as f2
        hdr = ctx.get("geom_fy2")
        if hdr is None:
            hdr = (f2.nom_read_header(path) if f2._is_nom_hdf(path)
                   else f2.read_header(path))
        H, dth, row0, col0, lon0 = f2.geom_of(hdr, meta["name"],
                                              nom=bool(ctx.get("nom")))
        return (lambda lon, lat: f2.geo_to_px_fy2(lon, lat, H, dth,
                                                  row0, col0, lon0)), lon0
    if kind == "GK2A":
        import gk2a_ingest as gk
        proj = ctx.get("proj")
        lon0 = (proj or {}).get("lon0") or 128.2
        if proj is None:
            prod = gk.load_product(path)
            proj = prod.get("proj")
            lon0 = (proj or {}).get("lon0") or 128.2
        return (lambda lon, lat: gk.ll_to_px_gk2a(lon, lat, proj)), lon0
    raise ValueError(f"{kind} 不是静止卫星圆盘数据")


def flatten_geo(kind, path, spec, mode, ctx):
    """GEO 圆盘 → 全球拉平层 (两遍: 粗算可见包围盒 → 本地 _SS× 网格采样)

    圆盘远端 limb 跨 ±180° 经线时返回两段 (主段 + 卷绕段), 每段自带包围盒。
    返回 [(tile_rgba, bounds, meta), ...]
    """
    img, meta = _render_disk(kind, path, spec, mode, ctx)
    proj, lon0 = _disk_proj(kind, path, ctx, meta, img.shape[0])
    h, w = img.shape[:2]

    def _proj(lon, lat):
        return proj(_wrap_lon(lon, lon0), lat)

    # 1) 粗网格求可见包围盒 (经度换算到星下点展开域, 可越过 ±180)
    lons_c = np.arange(-179.5, 180.0, 0.5)
    lats_c = np.arange(89.5, -90.0, -0.5)
    LO, LA = np.meshgrid(lons_c, lats_c)
    c, r, v = _proj(LO, LA)
    ok = v & (c >= -0.5) & (c <= w - 0.5) & (r >= -0.5) & (r <= h - 0.5)
    if not ok.any():
        raise ValueError("圆盘无可见区域")
    lon_eff = np.where(LO - lon0 < -180, LO + 360.0, LO)
    lon_b0, lon_b1 = float(np.min(lon_eff[ok])), float(np.max(lon_eff[ok]))
    lat_b0, lat_b1 = float(np.min(LA[ok])), float(np.max(LA[ok]))
    bx0 = max(np.floor(lon_b0) - 1.0, lon0 - 180.0)
    bx1 = min(np.ceil(lon_b1) + 1.0, lon0 + 180.0)
    by0 = max(np.floor(lat_b0) - 1.0, -90.0)
    by1 = min(np.ceil(lat_b1) + 1.0, 90.0)

    # 2) 本地高分辨率网格采样 (全球画布 _SS 倍密度, 展开域可跨 ±180)
    W2 = int(round((bx1 - bx0) / 360.0 * MAP_W * _SS))
    H2 = int(round((by1 - by0) / 180.0 * MAP_H * _SS))
    W2, H2 = max(16, min(W2, 4096)), max(16, min(H2, 4096))
    lg = np.linspace(bx0, bx1, W2)
    la = np.linspace(by1, by0, H2)
    LO2, LA2 = np.meshgrid(lg, la)
    c2, r2, v2 = _proj(LO2, LA2)
    ok2 = v2 & (c2 >= -0.5) & (c2 <= w - 0.5) & (r2 >= -0.5) & (r2 <= h - 0.5)
    ci = np.clip(np.round(c2), 0, w - 1).astype(np.int64)
    ri = np.clip(np.round(r2), 0, h - 1).astype(np.int64)
    rgb = np.dstack([img] * 3) if img.ndim == 2 else img
    # 灰度≈0 (太空/填充行) → 透明, 避免黑带盖住底图
    if img.ndim == 2:
        ok2 = ok2 & (img[ri, ci] > 2)
    tile = np.zeros((H2, W2, 4), np.uint8)
    flat = tile.reshape(-1, 4)
    idx = np.nonzero(ok2.ravel())[0]
    if idx.size:
        flat[idx] = np.column_stack([
            rgb[ri.ravel()[idx], ci.ravel()[idx]],
            np.full(idx.size, 255, np.uint8)])

    # 3) 按 ±180 经线分段 (每段独立包围盒, 前端按 px 矩形定位)
    def _bounds_of_span(lo0, lo1, col_a, col_b):
        b = {"lon0": float(lo0), "lon1": float(lo1),
             "lat0": float(by0), "lat1": float(by1),
             "tw": int(col_b - col_a), "th": H2}
        b.update(zip(("px0", "py0", "px1", "py1"), _rect_for_span(lo0, lo1)))
        return b

    def _rect_for_span(lo0, lo1):
        x0 = (lo0 + 180.0) / 360.0 * MAP_W
        x1 = (lo1 + 180.0) / 360.0 * MAP_W
        y0 = (90.0 - by1) / 180.0 * MAP_H
        y1 = (90.0 - by0) / 180.0 * MAP_H
        return (int(round(x0)), int(round(y0)),
                int(round(x1)), int(round(y1)))

    segments = []
    if bx1 <= 180.0:
        segments.append((tile, _bounds_of_span(bx0, bx1, 0, W2), meta))
    else:
        split = int(np.searchsorted(lg, 180.0, side="right"))
        if split > 0:
            segments.append((tile[:, :split],
                             _bounds_of_span(bx0, 180.0, 0, split), meta))
        if split < W2:
            lo0b, lo1b = lg[split] - 360.0, bx1 - 360.0
            segments.append((tile[:, split:],
                             _bounds_of_span(lo0b, lo1b, split, W2), meta))
    return segments


def flatten_fy3(path, spec, mode, ctx, geo_file=None):
    """FY-3 granule → 全球瓦片层 (导航经纬度插值 + 散点涂写)"""
    import fy3_mersi as f3
    img, meta = _render_disk("FY3", path, spec, mode, ctx)
    geo = ctx.get("geo")
    if geo is None:
        raise ValueError("无经纬度导航数据, 无法拉平叠加 (可指定伴随 GEO 文件)")
    lat2d, lon2d = geo["lat2d"], geo["lon2d"]
    h, w = img.shape[:2]
    # 采样步长 (5 的倍数, 使采样像元恰落在导航格网点上; 目标长边 ≤2048)
    s = 5 * max(1, int(np.ceil(w / 5.0 / 2048.0)),
                int(np.ceil(h / 5.0 / 2048.0)))
    rows = np.arange(0, h, s)
    cols = np.arange(0, w, s)
    sub = img[np.ix_(rows, cols)]
    # 导航双线性插值 (导航格 = 每 5 像元)
    ny = np.clip(rows / 5.0, 0, lat2d.shape[0] - 1)
    nx = np.clip(cols / 5.0, 0, lon2d.shape[1] - 1)
    y0 = np.floor(ny).astype(np.int64)
    x0 = np.floor(nx).astype(np.int64)
    y1 = np.minimum(y0 + 1, lat2d.shape[0] - 1)
    x1 = np.minimum(x0 + 1, lon2d.shape[1] - 1)
    fy = (ny - y0)[:, None]
    fx = (nx - x0)[None, :]

    def _bilinear(a2d):
        t = (a2d[np.ix_(y0, x0)] * (1 - fx) + a2d[np.ix_(y0, x1)] * fx) * (1 - fy) \
            + (a2d[np.ix_(y1, x0)] * (1 - fx) + a2d[np.ix_(y1, x1)] * fx) * fy
        return t

    lat = _bilinear(lat2d)
    lon = _bilinear(lon2d)
    ok = np.isfinite(lat) & np.isfinite(lon) \
        & (np.abs(lat) <= 90) & (np.abs(lon) <= 180)
    if sub.ndim == 2:
        ok = ok & (sub > 2)          # 太空/填充行 → 透明
        sub3 = np.dstack([sub] * 3)
    else:
        sub3 = sub
    # 涂写到局部地图画布 (bbox 内)
    x, y = lonlat_to_map_px(lon[ok], lat[ok])
    xi = np.round(x).astype(np.int64)
    yi = np.round(y).astype(np.int64)
    bounds = _bounds_of(lon[ok], lat[ok])
    if bounds is None:
        raise ValueError("有效导航点为空, 无法叠加")
    bx0 = max(int(np.floor(bounds["lon0"])) - 2, -180)
    bx1 = min(int(np.ceil(bounds["lon1"])) + 2, 180)
    by0 = max(int(np.floor(bounds["lat0"])) - 2, -90)
    by1 = min(int(np.ceil(bounds["lat1"])) + 2, 90)
    lx0, ly0 = lonlat_to_map_px(bx0, by1)          # 左上
    lx1, ly1 = lonlat_to_map_px(bx1, by0)          # 右下
    lx0, ly0 = int(np.floor(lx0)), int(np.floor(ly0))
    lx1, ly1 = int(np.ceil(lx1)), int(np.ceil(ly1))
    tile = np.zeros((ly1 - ly0, lx1 - lx0, 4), np.uint8)
    xi -= lx0
    yi -= ly0
    m = (xi >= 0) & (xi < tile.shape[1]) & (yi >= 0) & (yi < tile.shape[0])
    cols_flat = yi[m] * tile.shape[1] + xi[m]        # 后写覆盖先写 (行序)
    tile.reshape(-1, 4)[cols_flat] = np.column_stack([
        sub3.reshape(-1, sub3.shape[2])[np.nonzero(ok.ravel())[0][m]],
        np.full(int(m.sum()), 255, np.uint8)])
    bounds.update({"px0": lx0, "py0": ly0, "px1": lx1, "py1": ly1})
    return tile, bounds, meta


def bounds_px_rect(bounds):
    """bounds → 全球画布 (2048 空间) 像素矩形 (x0,y0,x1,y1)"""
    if bounds.get("px0") is not None:
        return (int(bounds["px0"]), int(bounds["py0"]),
                int(bounds["px1"]), int(bounds["py1"]))
    x0, y0 = lonlat_to_map_px(bounds["lon0"], bounds["lat1"])
    x1, y1 = lonlat_to_map_px(bounds["lon1"], bounds["lat0"])
    return (int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1)))


def _map_y_of(lat):
    return (90.0 - lat) / 180.0 * MAP_H


# ---------------- 底图与海岸线叠加层 ----------------

def _clip_seg(x, y):
    """折线点列 → 地图像素列表, 断开 ±180° 跨线大跳"""
    pts = []
    for i in range(len(x)):
        px, py = x[i], y[i]
        if i and (abs(px - pts[-1][0]) > MAP_W / 2):
            yield pts
            pts = []
        pts.append((px, py))
    if len(pts) >= 2:
        yield pts


def _draw_polylines(d, segs_lonlat, color, width):
    for seg in segs_lonlat:
        x, y = lonlat_to_map_px(seg[:, 0], seg[:, 1])
        for pts in _clip_seg(x, y):
            d.line(pts, fill=color, width=width, joint="curve")


def _graticule(d, color, width):
    for lat in range(-80, 90, 10):
        yy = _map_y_of(lat)
        d.line([(0, yy), (MAP_W, yy)], fill=color, width=width)
    for lon in range(-180, 180, 10):
        xx = (lon + 180.0) / 360.0 * MAP_W
        d.line([(xx, 0), (xx, MAP_H)], fill=color, width=width)


def _geo_segs(shp_key):
    p = fd._data_path(fd.MAP_FILES[shp_key])
    if not p:
        return []
    if p.endswith(".geojson"):
        return fd.load_geojson_segments(p)
    return fd.load_shp_polylines(p)


def base_map():
    """深色底图: 海岸线(灰) + 国界(暗灰) + 10° 经纬网(暗)"""
    img = Image.new("RGB", (MAP_W, MAP_H), (17, 19, 23))
    d = ImageDraw.Draw(img)
    _graticule(d, (48, 52, 58), 1)
    _draw_polylines(d, _geo_segs("coast_shp"), (105, 112, 120), 2)
    _draw_polylines(d, _geo_segs("border_shp"), (88, 94, 102), 1)
    return np.asarray(img)


def coastline_layer(show_borders=True, show_grid=True):
    """透明叠加层 (置顶于数据层): 亮黄海岸线 + 国界 + 经纬网"""
    img = Image.new("RGBA", (MAP_W, MAP_H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if show_grid:
        _graticule(d, NET + (200,), 1)
    _draw_polylines(d, _geo_segs("border_shp"), BORDER + (255,), 2)
    _draw_polylines(d, _geo_segs("coast_shp"), COAST + (255,), 3)
    return np.asarray(img)


def compose_stack(layers, coast_img):
    """按 z 序 (低→高) 合成层 + 海岸线置顶 → RGB 导出图

    layers: [(rgba_arr, x0, y0, x1, y1)] — 目标矩形为全球画布 (2048 空间)
            坐标; 瓦片原生分辨率不同 (GEO _SS× / FY3 采样) 时 LANCZOS 缩放粘贴
    """
    canvas = Image.new("RGBA", (MAP_W, MAP_H))
    for arr, x0, y0, x1, y1 in layers:
        wt, ht = max(1, x1 - x0), max(1, y1 - y0)
        im = Image.fromarray(arr)
        if im.size != (wt, ht):
            im = im.resize((wt, ht), Image.LANCZOS)
        canvas.alpha_composite(im, (max(int(x0), 0), max(int(y0), 0)))
    if coast_img is not None:
        canvas.alpha_composite(Image.fromarray(coast_img))
    return np.asarray(canvas.convert("RGB"))
