# -*- coding: utf-8 -*-
"""数据源自动识别 + 各卫星通道目录 + 场景分组表 (GUI 后端)

识别三种数据源:
  FY4 — FY-4A/4B AGRI L1 圆盘 NOM HDF  (fy4_decode)
  FY3 — FY-3 MERSI L1 轨道 HDF         (fy3_mersi)
  FY2 — FY-2 S-VISSR 展宽二进制        (fy2_svisr)
"""
import os
import re
import h5py


def _attr_str(attrs, name, default=""):
    try:
        v = attrs.get(name)
        if v is None:
            return default
        if isinstance(v, bytes):
            return v.decode(errors="replace").strip()
        return str(np_str(v)).strip()
    except Exception:
        return default


def np_str(v):
    try:
        import numpy as np
        return np.asarray(v).ravel()[0]
    except Exception:
        return v


# ---------------- 通道波长表 ----------------
# FY-4B AGRI 15 通道中心波长 (NSMC 官方仪器页面)
FY4B_WAVES = {1: "0.47", 2: "0.65", 3: "0.825", 4: "1.379", 5: "1.61",
              6: "2.25", 7: "3.75H", 8: "3.75L", 9: "6.25", 10: "6.95",
              11: "7.42", 12: "8.55", 13: "10.8", 14: "12.0", 15: "13.3"}
# FY-4A AGRI 14 通道 (无 3.75um 低增益 CH_08), 波长表自适应
FY4A_WAVES = {k: v for k, v in FY4B_WAVES.items() if k != 8}

CH_DESC = {
    1: "小粒子气溶胶，真彩色蓝", 2: "植被，0.5km 星上最锐", 3: "植被，真彩色伪绿",
    4: "卷云专用", 5: "低云/雪识别", 6: "卷云、粒子尺度", 7: "火点、高反照率",
    8: "地表（3.75 低增益）", 9: "高层水汽", 10: "中层水汽", 11: "低层水汽",
    12: "云", 13: "红外窗，看图首选", 14: "云、总水汽量", 15: "CO₂ 吸收段",
}

# ---------------- 场景分组 (依据观测应用场景) ----------------
SCENARIO_GROUPS = [
    {"id": "weather", "title": "综合天气监测",
     "note": "CH_13 灰度/伪彩，24h 全天候主力通道", "chans": [13]},
    {"id": "hrv", "title": "高分辨率可见光",
     "note": "0.5km 星上最锐，白天最清晰", "chans": [2]},
    {"id": "cloudheight", "title": "云顶高度判识",
     "note": "02 白亮+13 白=厚云(深对流)；02 白亮但 13 偏黄=低云/雾", "chans": [2, 13]},
    {"id": "cirrus", "title": "卷云判识",
     "note": "专显其他通道看不见的薄卷云", "chans": [4]},
    {"id": "fire", "title": "火点与高温源监测",
     "note": "夜间火点、高温目标", "chans": [7]},
    {"id": "vapor", "title": "水汽监测",
     "note": "高层/中层/低层水汽", "chans": [9, 10, 11]},
    {"id": "particle", "title": "云相态与粒子判识",
     "note": "低云/雪识别、卷云与粒子尺度", "chans": [5, 6]},
    {"id": "surface", "title": "地表温度与云分析",
     "note": "云、地表温度、CO₂ 吸收段", "chans": [12, 14, 15]},
]

IR_WINDOW_NUM = 13          # 各卫星红外窗伪彩"热度图"对应通道号语义


def satellite_class(kind):
    """轨道分类: GEO 静止 (FY4/FY2/GK2A) / LEO 极轨 (FY3)"""
    return "LEO" if kind == "FY3" else "GEO"


def mode_catalog(path, info):
    """可视化数据标签页模式表: 按通道目录波长自适应匹配

    返回 [{id,label,style,spec}]:
      cloud 黑白红外窗灰度 / temp 红蓝温标 / vapor 蓝白水汽 / tc 真彩色
    """
    chans = channel_catalog(path, info)

    def wave_num(w):
        try:
            return float(re.match(r"[\d.]+", str(w)).group())
        except Exception:
            return None

    vapor, temp = None, None
    for c in chans:
        if not c.get("ir"):
            continue
        w = wave_num(c.get("wave"))
        if w is None:
            continue
        if vapor is None and 6.0 <= w <= 7.6:
            vapor = c
        if temp is None and 10.2 <= w <= 11.6:
            temp = c
    if temp is None:
        irc = [c for c in chans if c.get("ir")]
        temp = irc[-1] if irc else None
    comp = composite_support(chans, info.get("kind"))
    modes = []
    if temp:
        modes.append({"id": "cloud", "label": "云图", "style": "黑白 · 红外窗区",
                      "spec": temp["num"]})
        modes.append({"id": "temp", "label": "温度图", "style": "红蓝温标",
                      "spec": temp["num"]})
    if vapor:
        modes.append({"id": "vapor", "label": "水汽图", "style": "蓝白增强",
                      "spec": vapor["num"]})
    if comp.get("truecolor"):
        modes.append({"id": "tc", "label": "真彩色", "style": "RGB 合成",
                      "spec": "tc"})
    return modes


def _is_ir(wave_str):
    """按波长判断 IR/VIS 徽标"""
    try:
        return float(re.match(r"[\d.]+", wave_str).group()) >= 3.0
    except Exception:
        return False


# ---------------- 识别 ----------------
def _h5_all_names(f):
    names = []

    def visit(name, obj):
        if isinstance(obj, h5py.Dataset):
            names.append(name)
    try:
        f.visititems(visit)
    except Exception:
        pass
    return names


def detect(path):
    """识别数据源类型。返回 info dict (kind/sat/instrument/stamp/size_mb/...)"""
    size_mb = os.path.getsize(path) / 1e6
    base = os.path.basename(path)
    info = {"path": path, "kind": None, "sat": "", "instrument": "",
            "stamp": "", "size_mb": round(size_mb, 1)}
    try:
        with h5py.File(path, "r") as f:
            a = f.attrs
            sat = _attr_str(a, "Satellite Name")
            sensor = _attr_str(a, "Sensor Name")
            date = _attr_str(a, "Observing Beginning Date")
            tim = _attr_str(a, "Observing Beginning Time")
            info["sat"] = sat or None
            info["instrument"] = sensor
            info["stamp"] = _stamp(date, tim, base)
            root_keys = list(f.keys())
            data_names = []
            if "Data" in f:
                data_names = [k for k in f["Data"].keys()]
            if any(k.startswith("NOMChannel") for k in data_names):
                info["kind"] = "FY4"
            elif any("EV_" in n for n in _h5_all_names(f)):
                info["kind"] = "FY3"
            elif "NOMChannelIR1" in root_keys or "NOMChannelVIS" in root_keys:
                # FY-2 NOM HDF 标称投影产品 (数据集在根组)
                info["kind"] = "FY2"
                info["fy2_mode"] = "NOM"
                import fy2_svisr
                try:
                    hdr = fy2_svisr.nom_read_header(path)
                    info["sat"] = hdr.get("sat") or sat
                    info["instrument"] = "VISSR"
                    info["stamp"] = hdr.get("stamp") or info["stamp"]
                except Exception:
                    pass
            elif sat.upper().replace("-", "").startswith("FY4") \
                    and "Navigation" in root_keys:
                # FY-4 纯导航 GEO 产品 (无图像数据组)
                info["kind"] = "FY4"
                info["nav_only"] = True
                info["instrument"] = _attr_str(a, "Sensor Identification Code") or sensor
    except OSError:
        pass
    if info["kind"] is None:
        # 非 HDF5 -> 探测 S-VISSR / CSV / GK-2A PGM
        import fy2_svisr
        probe = fy2_svisr.probe(path)
        if probe["ok"]:
            info["kind"] = "FY2"
            info["sat"] = probe["sat"]
            info["instrument"] = "VISSR"
            info["stamp"] = probe["stamp"]
            info["svisr"] = probe
        else:
            import gk2a_ingest
            try:
                gk = gk2a_ingest.load_product(path)
            except Exception:
                gk = None
            if gk and gk["dn"].ndim == 2:
                info["kind"] = "GK2A"
                info["sat"] = gk["sat"]
                info["instrument"] = "AMI (LRIT)"
                info["stamp"] = gk["stamp"]
                info["gk2a"] = {"name": gk["name"], "wave": gk["wave"],
                                "has_cbor": gk["proj"] is not None}
    if not info["sat"]:
        m = re.match(r"(FY\d[A-Z]?)", base.upper())
        info["sat"] = m.group(1) if m else "UNKNOWN"
    if not info["stamp"]:
        m = re.search(r"[_-](\d{8})[_-](\d{4,6})[_-]", base)
        if m:
            info["stamp"] = f"{m.group(1)}_{m.group(2)[:4]}"
    return info


def _stamp(date, tim, base):
    stamp = ""
    if date:
        stamp = date.replace("-", "")
        if tim:
            stamp += "_" + tim[:5].replace(":", "")
    if not stamp:
        m = re.search(r"[_-](\d{8})[_-](\d{4,6})[_-]", base)
        if m:
            stamp = f"{m.group(1)}_{m.group(2)[:4]}"
    return stamp


# ---------------- 通道目录 ----------------
def fy4_channels(path, info):
    waves = FY4A_WAVES if "4A" in info.get("sat", "").upper() else FY4B_WAVES
    try:
        with h5py.File(path, "r") as f:
            names = sorted(k for k in f["Data"].keys()
                           if k.startswith("NOMChannel"))
    except Exception:
        names = []
    out = []
    for n in names:
        num = int(re.search(r"(\d+)$", n).group(1))
        w = waves.get(num, "")
        out.append({"num": num, "name": n, "label": f"CH_{num:02d}",
                    "wave": w, "desc": CH_DESC.get(num, ""),
                    "ir": _is_ir(w) if w else False})
    return out


def channel_catalog(path, info):
    """统一入口: 返回该文件可用通道列表 [{num,name,label,wave,desc,ir}]"""
    kind = info.get("kind")
    if kind == "FY4":
        return fy4_channels(path, info)
    if kind == "FY3":
        import fy3_mersi
        return fy3_mersi.channel_catalog(path, info)
    if kind == "FY2":
        import fy2_svisr
        return fy2_svisr.channel_catalog(path, info)
    if kind == "GK2A":
        import gk2a_ingest
        return gk2a_ingest.channel_catalog(path, info)
    return []


def composite_support(channels, kind=None):
    """按数据源类型与通道在场情况判断合成产品能力
    FY-2 VISSR 无真彩色所需波段 (通道号与波段号无对应关系, 必须按 kind 排除)"""
    if kind in ("FY2", "GK2A"):
        ir_num = next((c["num"] for c in channels if c.get("ir")), None)
        return {"truecolor": False, "ir_color": ir_num is not None,
                "ir_channel": ir_num}
    nums = {c["num"] for c in channels}
    waves = {c["num"]: c.get("wave") for c in channels}
    ir_chans = [c for c in channels if c.get("ir")]
    ir_main = None
    for c in channels:                       # 优先 10.x um 红外窗
        if c.get("ir") and re.match(r"10\.", str(waves[c["num"]] or "")):
            ir_main = c["num"]
            break
    if ir_main is None and ir_chans:
        ir_main = ir_chans[-1]["num"]
    return {
        "truecolor": bool({1, 2, 3} <= nums),
        "ir_color": ir_main is not None,
        "ir_channel": ir_main,
    }


def scenario_catalog(channels):
    """场景分组 + 可用性过滤; 末尾附全通道清单组"""
    nums = {c["num"] for c in channels}
    groups = []
    for g in SCENARIO_GROUPS:
        avail = [n for n in g["chans"] if n in nums]
        groups.append({"id": g["id"], "title": g["title"], "note": g["note"],
                       "chans": g["chans"], "available": avail,
                       "partial": bool(avail) and len(avail) < len(g["chans"])})
    groups.append({"id": "all", "title": "全通道清单", "note": "全部可用通道",
                   "chans": sorted(nums), "available": sorted(nums),
                   "partial": False})
    return groups
