# -*- coding: utf-8 -*-
"""卫星过境计算: TLE/OMM + SGP4 成像覆盖判定 (FY-3 全系列)

数据源优先级: %APPDATA% 缓存 -> 内置兜底 data/tle_fy3_fallback.txt
在线更新: CelesTrak GROUP=weather (TLE 优先, 失败自动切 OMM json —
CelesTrak 已宣布 TLE 格式将停用, OMM 路径保证将来无感过渡)
判定口径: 星下点与目标点大圆距离 < 刈幅/2 (用户确认: 仅成像覆盖)
"""
import json
import math
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

from sgp4.api import Satrec, jday, WGS72
from sgp4.omm import initialize as _omm_init

CELESTRAK_TLE = ("https://celestrak.org/NORAD/elements/gp.php"
                 "?GROUP=weather&FORMAT=tle")
CELESTRAK_OMM = ("https://celestrak.org/NORAD/elements/gp.php"
                 "?GROUP=weather&FORMAT=json")
_TLE_RE = re.compile(r"(FENGYUN 3[^\n]*\n+1 .*\n+2 .*)")
_REARTH = 6371.0          # km, 星下点大圆判定用球面近似
_ARC_MARGIN_KM = 100.0    # 覆盖判定余量 (边缘像素半宽)

# 成像刈幅 (km, 可按官方参数修正)
SAT_WIDTH_KM = {
    "FY-3A": 2800.0, "FY-3B": 2800.0, "FY-3C": 2800.0,      # VIRR 1000m
    "FY-3D": 1450.0, "FY-3E": 1450.0, "FY-3F": 1450.0,      # MERSI-II
    "FY-3G": 1450.0, "FY-3H": 1450.0,                        # MERSI-II/LL
}
# 卫星显示顺序 (计算输出排序用)
SAT_ORDER = ["FY-3A", "FY-3B", "FY-3C", "FY-3D",
             "FY-3E", "FY-3F", "FY-3G", "FY-3H"]


def _norm_name(tle_name):
    """'FENGYUN 3D' -> 'FY-3D'"""
    m = re.match(r"FENGYUN\s+3([A-Z])", tle_name.strip().upper())
    return f"FY-3{m.group(1)}" if m else tle_name.strip()


def _norm_text(txt):
    """CRLF/CR -> LF (CelesTrak 响应 CRLF + Windows 文本写入会变 \r\r\n)"""
    return txt.replace("\r\n", "\n").replace("\r", "\n")


def _data_file(name):
    """兜底数据文件: 打包资源根 (sys._MEIPASS) 或 源码目录同级 data/"""
    cands = []
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(sys._MEIPASS, name))
    cands.append(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              os.pardir, "data", name))
    for p in cands:
        if os.path.isfile(p):
            return p
    return None


# ---------------- 在线获取 ----------------
def _http(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=timeout).read().decode()


def fetch_tle():
    """在线获取 FY-3 系列轨道数据。TLE 优先, 失败自动切 OMM (json)。

    返回 {"sats": {name: {...}}, "format": "tle"|"omm", "saved_at": iso}
    """
    try:
        txt = _norm_text(_http(CELESTRAK_TLE))
        blocks = _TLE_RE.findall(txt)
        if not blocks:
            raise ValueError("响应中无 FY-3 TLE")
        sats = {}
        for b in blocks:
            lines = [x for x in b.splitlines() if x.strip()]
            sats[_norm_name(lines[0])] = {
                "format": "tle", "l1": lines[1].strip(), "l2": lines[2].strip()}
        return _wrap_tle_data(sats, "tle")
    except Exception as tle_err:
        # OMM fallback (CelesTrak TLE 停用时此路径接管)
        data = json.loads(_http(CELESTRAK_OMM, timeout=40))
        sats = {}
        for o in data:
            oname = str(o.get("OBJECT_NAME", "")).upper()
            if not oname.startswith("FENGYUN 3"):
                continue
            sats[_norm_name(oname)] = {"format": "omm", "fields": o}
        if not sats:
            raise ValueError(f"TLE/OMM 均无 FY-3 数据 (TLE 错误: {tle_err})")
        return _wrap_tle_data(sats, "omm")


def _wrap_tle_data(sats, fmt):
    return {"sats": sats, "format": fmt,
            "saved_at": datetime.now(timezone.utc).isoformat()}


# ---------------- 缓存 / 兜底 ----------------
def cache_path(appdata_dir):
    return os.path.join(appdata_dir, "tle_fy3.json")


def save_tle_cache(appdata_dir, data):
    os.makedirs(appdata_dir, exist_ok=True)
    with open(cache_path(appdata_dir), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)


def load_tle(appdata_dir):
    """返回 (data|None, source_str)。缓存优先, 其次内置兜底。"""
    p = cache_path(appdata_dir)
    if os.path.isfile(p):
        try:
            with open(p, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            if d.get("sats"):
                return d, "cache"
        except Exception:
            pass
    bp = _data_file("tle_fy3_fallback.txt")
    if bp:
        try:
            with open(bp, "r", encoding="utf-8") as fh:
                txt = _norm_text(fh.read())
            blocks = _TLE_RE.findall(txt)
            if blocks:
                sats = {}
                for b in blocks:
                    lines = [x for x in b.splitlines() if x.strip()]
                    sats[_norm_name(lines[0])] = {
                        "format": "tle", "l1": lines[1].strip(),
                        "l2": lines[2].strip()}
                return _wrap_tle_data(sats, "tle"), "builtin"
        except Exception:
            pass
    return None, "none"


def tle_epoch(data):
    """TLE 数据纪元 (取最新卫星的历元日期, YYYY-MM-DD)"""
    best = None
    for d in (data or {}).get("sats", {}).values():
        if d.get("format") == "omm":
            ep = str(d["fields"].get("EPOCH", ""))[:10]
        else:
            l1 = d.get("l1", "")
            yy = int(l1[18:20])
            year = 2000 + yy if yy < 57 else 1900 + yy
            doy = float(l1[20:32])
            dt = datetime(year, 1, 1) + timedelta(days=doy - 1)
            ep = dt.date().isoformat()
        if ep > (best or ""):
            best = ep
    return best or ""


def build_satrecs(sats_dict):
    """轨道数据 -> {name: Satrec}; 每颗初始化后试传播一次校验有效性"""
    out = {}
    now = datetime.now(timezone.utc)
    jd, fr = jday(now.year, now.month, now.day, now.hour, now.minute,
                  now.second)
    for name, d in sats_dict.items():
        try:
            if d.get("format") == "omm":
                sat = Satrec()
                _omm_init(sat, d["fields"], WGS72)
            else:
                sat = Satrec.twoline2rv(d["l1"], d["l2"])
            err, _r, _v = sat.sgp4(jd, fr)
            if err == 0:
                out[name] = sat
        except Exception:
            continue
    return out


# ---------------- 几何 ----------------
def _gmst_rad(jd_full):
    d = jd_full - 2451545.0
    return math.radians((280.46061837 + 360.98564736629 * d) % 360.0)


def _subpoint_latlon(x, y, z, jd_full):
    """TEME -> 星下点 (地心纬度/经度, 弧度)。经度减 GMST 修正地球自转"""
    lat = math.atan2(z, math.hypot(x, y))
    lon = math.atan2(y, x) - _gmst_rad(jd_full)
    lon = (lon + math.pi) % (2 * math.pi) - math.pi
    return lat, lon


def _angdist(lat1, lon1, lat2, lon2):
    """大圆角距 (弧度)"""
    c = (math.sin(lat1) * math.sin(lat2)
         + math.cos(lat1) * math.cos(lat2) * math.cos(lon1 - lon2))
    return math.acos(max(-1.0, min(1.0, c)))


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def passes(lat, lon, satrecs, hours, widths=None, coarse_s=30.0, fine_s=5.0):
    """成像覆盖过境计算: 星下点与目标大圆距离 < 刈幅/2 + 余量。

    返回 [{sat, start, end, dur_s, min_dist_km, tca}] 按 (sat 顺序, start) 排序
    时间均为 UTC ISO 字符串
    """
    widths = widths or SAT_WIDTH_KM
    lat0, lon0 = math.radians(lat), math.radians(lon)
    margin = _ARC_MARGIN_KM / _REARTH           # 弧度余量
    start = datetime.now(timezone.utc)
    end = start + timedelta(hours=hours)
    jd0, fr0 = jday(start.year, start.month, start.day, start.hour,
                    start.minute, start.second)
    total = int(hours * 3600)

    all_arcs = []
    for name in SAT_ORDER:
        sat = satrecs.get(name)
        if sat is None:
            continue
        ang_max = min(widths.get(name, 1450.0) / 2.0 / _REARTH + margin,
                      math.pi)
        cos_max = math.cos(ang_max)
        # 目标单位向量 (球面): (sin lat, cos lat cos lon, cos lat sin lon)
        tvec = (math.sin(lat0),
                math.cos(lat0) * math.cos(lon0),
                math.cos(lat0) * math.sin(lon0))

        def _dist(s):
            fr = fr0 + s / 86400.0
            err, r, _v = sat.sgp4(jd0, fr)
            if err:
                return None
            x, y, z = r
            n = math.sqrt(x * x + y * y + z * z)
            if n == 0:
                return None
            latp, lonp = _subpoint_latlon(x, y, z, jd0 + fr)
            return _angdist(lat0, lon0, latp, lonp)

        def _t(s):
            return start + timedelta(seconds=s)

        arcs = []
        prev_in = False
        arc_start = None
        arc_min = None
        arc_min_s = None
        s = 0.0
        last_d = None
        while s <= total:
            d = _dist(s)
            cur_in = d is not None and d <= ang_max
            if cur_in and not prev_in:
                arc_start = s
                arc_min, arc_min_s = d, s
                # 细化进入边界 (向前回溯 5s 步长)
                a = max(0.0, s - coarse_s)
                if last_d is not None and last_d is not None:
                    a = max(0.0, s - coarse_s)
                while a < s and (_dist(a) is None or _dist(a) > ang_max):
                    a += fine_s
                arc_start = a
            elif cur_in and prev_in and d is not None and d < arc_min:
                arc_min, arc_min_s = d, s
            if prev_in and not cur_in:
                # 细化退出边界
                b = s
                while b > arc_start and (_dist(b) is None or _dist(b) > ang_max):
                    b -= fine_s
                arcs.append({"sat": name,
                             "start_s": arc_start, "end_s": b,
                             "min_dist_km": arc_min * _REARTH,
                             "tca_s": arc_min_s})
                arc_min = None
            prev_in = cur_in
            last_d = d
            s += coarse_s
        if prev_in and arc_start is not None and arc_min is not None:
            arcs.append({"sat": name,
                         "start_s": arc_start, "end_s": float(total),
                         "min_dist_km": arc_min * _REARTH,
                         "tca_s": arc_min_s})

        for a in arcs:
            all_arcs.append({
                "sat": name,
                "start": _iso(_t(a["start_s"])),
                "end": _iso(_t(a["end_s"])),
                "dur_s": int(a["end_s"] - a["start_s"]),
                "min_dist_km": round(a["min_dist_km"], 1),
                "tca": _iso(_t(a["tca_s"])),
            })
    all_arcs.sort(key=lambda a: (a["start"], a["sat"]))
    return all_arcs
