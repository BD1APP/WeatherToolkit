# -*- coding: utf-8 -*-
"""FY-2 S-VISSR2.0 展宽数据解码器 (02 批: FY-2C/D/E/F/G/H)

支持两种数据形态 (均来自 S-VISSR2.0 官方格式):
  eff — 解调/解扰后的有效信息比特流, 每线 44356 字节 (自接收经解调器输出 / 部分归档)
  raw — 含同步码的原始线 (每线 45606 字节), 数据区经 PN 加扰, 解扰需密钥序列, 暂不支持
归档压缩格式 (CSV) 与其他变体待真实样例校准, 探测失败时给出明确提示。

每线有效信息 12 段 (比特):
  文件段(20408) IR1~IR3 高8位(20408x3) VIS1~VIS4(57060x4) IR1~IR3 低2位(6662x3) IR4(24990)
  IR 图像 2291 像素/线 x 2500 线 (10bit); VIS 9164 像素 x 10000 行 (4 探元 x 2500 圈, 6bit)
文件段内含: 状态块(线时间/行号) 常数块(星下点经度/高度/采样角/星下点行列号) 定标块
"""
import os
import re
import struct
import numpy as np
import h5py
from PIL import Image, ImageDraw

import fy4_decode as fd

# ---------------- 格式常量 (02 批 S-VISSR2.0) ----------------
SYNC_BITS = 10000
LINE_BITS_EFF = 354848           # 有效信息 (不含同步码)
LINE_BYTES_EFF = LINE_BITS_EFF // 8   # 44356
LINE_BITS_RAW = SYNC_BITS + LINE_BITS_EFF
LINE_BYTES_RAW = LINE_BITS_RAW // 8   # 45606

# 段比特偏移 (有效信息内, 0 基): (seg_start, seg_len)
SEG_FILE = (0, 20408)
SEG_IR_H = [(20408, 20408), (40816, 20408), (61224, 20408)]      # IR1~IR3 高8位
SEG_VIS = [(81632, 57060), (138692, 57060), (195752, 57060),
           (252812, 57060)]                                      # VIS1~VIS4
SEG_IR_L = [(309872, 6662), (316534, 6662), (323196, 6662)]      # IR1~IR3 低2位
SEG_IR4 = (329858, 24990)                                        # IR4 10bit

IR_W = 2291                      # 红外通道每线像素数
IR_LINES = 2500                  # 红外通道总行数
VIS_W = 9164                     # 可见光每线像素数
VIS_LINES = IR_LINES * 4         # 可见光总行数 (4 探元/圈)

# ---------------- 格式常量 (02 批 CSV 压缩归档) ----------------
# 每记录 41260B: 记录号16bit + 行质量码8bit + DOC(2B标志+2291B) + IR×4(2B标志+2291×10bit+2bit填充)
#               + VIS×4(2B标志+9164×6bit) + 尾部填充; 第 0 记录为 ASCII 元数据记录
CSV_REC_BYTES = 41260
CSV_REC_BITS = CSV_REC_BYTES * 8
CSV_DOC_DATA = (40, 18328)                          # DOC 文件段数据 (2291B)
CSV_IR_DATA = [(18384, 22910), (40312, 22910),
               (63240, 22910), (86168, 22910)]      # IR1~IR4 10bit 已拼装
CSV_VIS_DATA = [(109096, 54984), (164096, 54984),
                (219096, 54984), (274096, 54984)]   # VIS1~VIS4 6bit

SATS_FLAG = {0x23: "FY-2C", 0x24: "FY-2D", 0x25: "FY-2E",
             0x26: "FY-2F", 0x27: "FY-2G", 0x28: "FY-2H"}

CH_INFO = [
    {"num": 1, "name": "VIS", "label": "VIS", "wave": "0.75", "ir": False,
     "desc": "可见光 0.55~0.90μm，白天云/雪/水体 (1.25km)"},
    {"num": 2, "name": "IR1", "label": "IR1", "wave": "10.8", "ir": True,
     "desc": "长波红外窗 10.3~11.3μm，昼夜云/下垫面温度 (5km)"},
    {"num": 3, "name": "IR2", "label": "IR2", "wave": "12.0", "ir": True,
     "desc": "红外分裂窗 11.5~12.5μm，昼夜云 (5km)"},
    {"num": 4, "name": "IR3", "label": "IR3", "wave": "6.75", "ir": True,
     "desc": "水汽 6.3~7.6μm，中高层水汽/半透明卷云顶温 (5km)"},
    {"num": 5, "name": "IR4", "label": "IR4", "wave": "3.75", "ir": True,
     "desc": "中波红外 3.5~4.0μm，火点/高温目标 (5km)"},
]


# ---------------- 探测 ----------------
def _bcd(b):
    b = int(b)
    return (b >> 4) * 10 + (b & 0x0F)


def _line0_bits(path, mode):
    """读取第 0 线有效信息比特"""
    with open(path, "rb") as fh:
        if mode == "eff":
            head = fh.read(LINE_BYTES_EFF)
        else:
            fh.seek(SYNC_BITS // 8)
            head = fh.read(LINE_BYTES_EFF)
    return np.unpackbits(np.frombuffer(head, dtype=np.uint8))


def probe(path):
    """探测 S-VISSR 文件形态与头信息。返回 {ok, mode, n_lines, sat, stamp, msg}"""
    res = {"ok": False, "mode": None, "n_lines": 0, "sat": "", "stamp": "", "msg": ""}
    size = os.path.getsize(path)
    base = os.path.basename(path).upper()
    mode, n_lines = None, 0
    with open(path, "rb") as fh:
        head = fh.read(256)
    if size % CSV_REC_BYTES == 0 and b"CSVS" in head:
        mode, n_lines = "csv", size // CSV_REC_BYTES - 1
    elif size % LINE_BYTES_EFF == 0 and size // LINE_BYTES_EFF >= 8:
        mode, n_lines = "eff", size // LINE_BYTES_EFF
    elif size % LINE_BYTES_RAW == 0 and size // LINE_BYTES_RAW >= 8:
        mode, n_lines = "raw", size // LINE_BYTES_RAW
    if mode is None:
        res["msg"] = (f"文件长度 {size} 不符合 FY-2 数据线长 "
                      f"(CSV 归档 {CSV_REC_BYTES}B/记录、有效信息 {LINE_BYTES_EFF}B/线 "
                      f"或含同步码 {LINE_BYTES_RAW}B/线)。")
        return res
    if mode == "csv":
        meta = _csv_metadata(path)
        sat = meta.get("sat") or _sat_from_name(base)
        res.update(ok=True, mode=mode, n_lines=max(n_lines, 0), sat=sat,
                   stamp=meta.get("stamp", ""),
                   msg=f"CSV 压缩归档 ({n_lines} 行, 质量 QID={meta.get('qid', '?')})")
        return res
    bits = _line0_bits(path, mode)
    # 文件段 ID = 16bit 全 0 (强校验)
    if bits[:16].any():
        res["msg"] = "线首 16bit 段识别码非 0, 结构与 S-VISSR2.0 不符"
        return res
    if mode == "raw":
        res["msg"] = ("检测到含同步码的原始比特流 (数据区经 PN 加扰), "
                      "需要解扰序列方可解码, 当前版本暂不支持。")
        return res
    info = _seg_bytes(bits, *SEG_FILE)[1]      # 文件段信息区 2291 字节
    hdr = parse_header(info)
    sat = hdr.get("sat") or (_sat_from_name(base))
    res.update(ok=True, mode=mode, n_lines=n_lines, sat=sat,
               stamp=hdr.get("stamp", ""), msg="S-VISSR2.0 有效信息流 (解扰后)")
    return res


def _csv_metadata(path):
    """CSV 元数据记录 (记录 0) 解析: CSVS 后按空格分词"""
    out = {}
    try:
        with open(path, "rb") as fh:
            head = fh.read(512)
        i = head.find(b"CSVS")
        if i < 0:
            return out
        toks = head[i:].decode("ascii", "replace").split()
        # CSVS 版本 生产商 观测时间 生成时间 卫星名 仪器名 记录长度 记录数 QID
        if len(toks) >= 9:
            out["sat"] = toks[5]
            out["stamp"] = toks[3].replace("-", "").replace(".", "")[:12]
            out["qid"] = toks[9] if len(toks) > 9 else toks[8]
    except Exception:
        pass
    return out


def _sat_from_name(base):
    m = re.search(r"FY2([CDEFGH])", base)
    return f"FY-2{m.group(1)}" if m else ""


def _seg_bytes(bits, seg_start, seg_len):
    """段内: (ID 码字节, 信息载荷字节)"""
    payload = np.packbits(bits[seg_start + 16: seg_start + seg_len])
    return np.packbits(bits[seg_start: seg_start + 16]), payload


# ---------------- 文件段头解析 ----------------
def parse_header(info):
    """解析文件段信息区 (2291 字节): 状态块 + 常数块 (+定标块)"""
    hdr = {}
    st = info[0:126]
    try:
        y = _bcd(st[17]) * 100 + _bcd(st[18])
        hdr["stamp"] = (f"{y:04d}{_bcd(st[19]):02d}{_bcd(st[20]):02d}"
                        f"_{_bcd(st[21]):02d}{_bcd(st[22]):02d}")
        hdr["line_count"] = ((st[65] & 0x0F) << 8) | st[66]   # 12bit 行计数
        hdr["sat_flag"] = st[89]
        hdr["sat"] = SATS_FLAG.get(st[89], "")
    except Exception:
        pass
    cn = info[126:190]
    a, b = struct.unpack(">i", cn[0:4])[0], struct.unpack("<i", cn[0:4])[0]
    endian = ">" if abs(a - 6378137) < abs(b - 6378137) else "<"   # 自动判端序
    i4 = lambda off: struct.unpack(endian + "i", cn[off:off + 4])[0]
    hdr["equator_radius"] = i4(0)
    hdr["sat_height"] = i4(4)
    hdr["ir_step_angle_nrad"] = i4(8)
    hdr["ir_sample_angle_nrad"] = i4(12)
    hdr["sub_lat_mdeg"] = i4(16)
    hdr["sub_lon_mdeg"] = i4(20)
    hdr["ir1_center_row"] = i4(24)
    hdr["ir1_center_col"] = i4(28)
    if not (6000000 < hdr["sat_height"] < 100000000
            and abs(hdr["ir_sample_angle_nrad"]) > 0):
        hdr["geometry_ok"] = False
    else:
        hdr["geometry_ok"] = True
        hdr["sub_lon_deg"] = hdr["sub_lon_mdeg"] / 1000.0
    hdr["cal1"] = info[832:1088]     # 定标数据块1 (256B)
    hdr["cal2"] = info[1088:2112]    # 定标数据块2 (1024B)
    return hdr


def read_header(path, mode="eff"):
    """读取文件段 (CSV 取记录 1 的 DOC; eff/raw 取首线)"""
    if mode == "csv":
        with open(path, "rb") as fh:
            fh.seek(CSV_REC_BYTES)                 # 跳过元数据记录
            bits = np.unpackbits(np.frombuffer(fh.read(CSV_REC_BYTES), np.uint8))
        s, ln = CSV_DOC_DATA
        info = np.packbits(bits[s:s + ln])
    else:
        with open(path, "rb") as fh:
            fh.seek(SYNC_BITS // 8 if mode == "raw" else 0)
            bits = np.unpackbits(np.frombuffer(fh.read(LINE_BYTES_EFF), np.uint8))
        info = np.packbits(bits[SEG_FILE[0] + 16: SEG_FILE[0] + SEG_FILE[1]])
    return parse_header(info.tobytes())


# ---------------- 线解码 ----------------
def _iter_bits(path, mode):
    """逐线返回比特数组 (csv 为 41260B 记录, 已跳过元数据记录)"""
    if mode == "csv":
        n = os.path.getsize(path) // CSV_REC_BYTES - 1
        with open(path, "rb") as fh:
            fh.seek(CSV_REC_BYTES)
            for i in range(n):
                raw = fh.read(CSV_REC_BYTES)
                yield np.unpackbits(np.frombuffer(raw, dtype=np.uint8))
        return
    n = os.path.getsize(path) // (LINE_BYTES_RAW if mode == "raw" else LINE_BYTES_EFF)
    step = LINE_BYTES_RAW if mode == "raw" else LINE_BYTES_EFF
    with open(path, "rb") as fh:
        for i in range(n):
            raw = fh.read(step)
            if mode == "raw":
                raw = raw[SYNC_BITS // 8:]
            yield np.unpackbits(np.frombuffer(raw, dtype=np.uint8))


def _bits6(x):
    w = np.array([32, 16, 8, 4, 2, 1], dtype=np.uint16)
    return (x.reshape(-1, 6) * w).sum(axis=1)


def _bits10(x):
    w = np.array([512, 256, 128, 64, 32, 16, 8, 4, 2, 1], dtype=np.uint16)
    return (x.reshape(-1, 10) * w).sum(axis=1)


def decode_channel(path, chan, progress_cb=None):
    """解码整圆盘通道。chan ∈ VIS/IR1/IR2/IR3/IR4
    返回 (np.ndarray, header, n_lines):
      VIS -> uint8 (n*4, 9164); IR* -> uint16 10bit DN (n, 2291)
    """
    pr = probe(path)
    if not pr["ok"]:
        raise ValueError(pr["msg"])
    mode = pr["mode"]
    n_lines = pr["n_lines"]
    it = _iter_bits(path, mode)
    if mode == "csv":                          # CSV: IR 10bit 已拼装, VIS 6bit
        if chan == "VIS":
            img = np.zeros((n_lines * 4, VIS_W), dtype=np.uint8)
            for i, bits in enumerate(it):
                for d, (s, ln) in enumerate(CSV_VIS_DATA):
                    img[i * 4 + d] = _bits6(bits[s:s + VIS_W * 6]).astype(np.uint8) << 2
                if progress_cb:
                    progress_cb(i + 1, n_lines * 4)
            return img, read_header(path, mode), n_lines * 4
        idx = {"IR1": 0, "IR2": 1, "IR3": 2, "IR4": 3}[chan]
        img = np.zeros((n_lines, IR_W), dtype=np.uint16)
        for i, bits in enumerate(it):
            s, ln = CSV_IR_DATA[idx]
            img[i] = _bits10(bits[s:s + IR_W * 10])
            if progress_cb:
                progress_cb(i + 1, n_lines)
        return img, read_header(path, mode), n_lines
    if chan == "VIS":
        img = np.zeros((n_lines * 4, VIS_W), dtype=np.uint8)
        for i, bits in enumerate(it):
            for d, (s, ln) in enumerate(SEG_VIS):
                row = i * 4 + d
                img[row] = _bits6(bits[s + 12: s + 12 + VIS_W * 6]).astype(np.uint8) << 2
            if progress_cb:
                progress_cb(i + 1, n_lines * 4)
        return img, read_header(path, mode), n_lines * 4
    idx = {"IR1": 0, "IR2": 1, "IR3": 2, "IR4": None}[chan]
    img = np.zeros((n_lines, IR_W), dtype=np.uint16)
    for i, bits in enumerate(it):
        if idx is None:                       # IR4: 独立 10bit 段
            s, ln = SEG_IR4
            img[i] = _bits10(bits[s + 16: s + 16 + IR_W * 10])
        else:                                 # IR1~IR3: 高8位 + 低2位
            hs, _ = SEG_IR_H[idx]
            ls, _ = SEG_IR_L[idx]
            hi = np.packbits(bits[hs + 16: hs + 16 + IR_W * 8])
            lo = bits[ls + 16: ls + 16 + IR_W * 2].reshape(IR_W, 2)
            img[i] = (hi.astype(np.uint16) << 2) | (lo[:, 0] * 2 + lo[:, 1])
        if progress_cb:
            progress_cb(i + 1, n_lines)
    return img, read_header(path, mode), n_lines


def calibrate(img, chan, hdr, tables=None):
    """DN -> 物理量: IR* 经定标表转亮温(K); VIS 6bit 转反照率(%)
    tables: 跨行收集拼装的完整定标表 {chan: lut}; 不可用时回退块内查表/线性近似"""
    if chan.startswith("VIS"):
        return img.astype(np.float32) / 255.0 * 100.0
    lut, scale = None, 0.0
    if tables and chan in tables:
        t = np.asarray(tables[chan], np.float32)
        if t.size and 150 < np.nanmedian(t[np.isfinite(t)]) < 340:
            lut, scale = t, 1.0
    if lut is None:
        raw = np.frombuffer(hdr["cal2"], dtype=">u2").astype(np.float32)[:1024]
        if raw.size:
            med = np.median(raw[raw > 0]) if (raw > 0).any() else 0
            for sc, lo, hi in ((0.1, 1500, 3400), (1.0, 150, 340),
                               (0.01, 15000, 34000)):
                if lo <= med <= hi:
                    lut, scale = raw, sc
                    break
    if lut is not None and scale:
        bt = np.where(img < lut.size, lut[np.clip(img, 0, lut.size - 1)] * scale,
                      np.nan)
        if 150 < np.nanmedian(bt) < 340:
            return bt
    # 定标表不可用: 线性回退 (亮温随 DN 递减, 0=330K, 1023=190K)
    return 330.0 - img.astype(np.float32) / 1023.0 * 140.0


# ---------------- 定标块跨行收集 (子交换组拼装) ----------------
# 定标块2 (25600B = 25 组×1024B) 布局: 0~256 标志头; VIS1~4 各 64×f32
# (块内 256~1280); IR1~4 各 1024×f32 (块内 1280~17664); 组号 = DOC[191], 200 行周期
def _doc_bytes(bits, mode):
    if mode == "csv":
        s, ln = CSV_DOC_DATA
        return np.packbits(bits[s:s + ln]).tobytes()
    return np.packbits(
        bits[SEG_FILE[0] + 16: SEG_FILE[0] + SEG_FILE[1]]).tobytes()


def harvest_calibration(path, mode, max_lines=480):
    """扫描前若干行, 收集 25 个子交换组的定标块1/2 (每组每 8 行重复, 200 行一周期)"""
    g1, g2 = {}, {}
    for i, bits in enumerate(_iter_bits(path, mode)):
        info = _doc_bytes(bits, mode)
        g = info[191]
        g1.setdefault(g, info[832:1088])
        g2.setdefault(g, info[1088:2112])
        if len(g1) >= 25 and len(g2) >= 25:
            break
        if i + 1 >= max_lines:
            break
    return g1, g2


def _assemble(groups, block_size, chunk):
    buf = bytearray(block_size)
    for g, data in groups.items():
        off = g * chunk
        if 0 <= off and off + len(data) <= block_size:
            buf[off:off + len(data)] = data
    return bytes(buf)


def _valid_f32_table(raw, lo, hi, min_frac=0.5):
    f32 = np.frombuffer(raw, ">f4")
    fin = f32[np.isfinite(f32) & (f32 != 0)]
    if fin.size < min_frac * f32.size:
        return None
    if not (lo < np.median(fin) < hi):
        return None
    f32le = np.frombuffer(raw, "<f4")
    finle = f32le[np.isfinite(f32le) & (f32le != 0)]
    if finle.size >= min_frac * f32le.size and lo < np.median(finle) < hi \
            and abs(np.median(finle) - np.median(fin)) > 1e-3:
        # 两种端序都"合理"时取更接近物理区间的
        return finle.mean() if abs(np.median(finle) - 260) < \
            abs(np.median(fin) - 260) else f32
    return f32


def cal_tables(path, mode):
    """跨行拼装完整定标表: 优先定标块2 (1024 级), 回退定标块1 (256 级插值)。
    返回 {chan: lut} (IR1~IR4 1024 级 / VIS 64 级), 无有效表时返回 {}"""
    out = {}
    try:
        g1, g2 = harvest_calibration(path, mode)
    except Exception:
        return out
    if len(g2) >= 20:
        blk = _assemble(g2, 25600, 1024)
        for i, chan in enumerate(("IR1", "IR2", "IR3", "IR4")):
            t = _valid_f32_table(blk[1280 + 4096 * i: 1280 + 4096 * (i + 1)],
                                 100, 400)
            if t is not None:
                out[chan] = t.astype(np.float32)
        t = _valid_f32_table(blk[256:512], 0, 150)   # VIS 探元表一致取 VIS1
        if t is not None:
            out["VIS"] = t.astype(np.float32)
    if "IR1" not in out and len(g1) >= 20:
        blk = _assemble(g1, 6400, 256)
        for i, chan in enumerate(("IR1", "IR2", "IR3", "IR4")):
            t = _valid_f32_table(blk[1280 + 1024 * i: 1280 + 1024 * (i + 1)],
                                 100, 400)
            if t is not None:                    # 256 级 (步长 4) → 插值 1024 级
                full = np.interp(np.arange(1024),
                                 np.arange(0, 1024, 4), t.astype(np.float64))
                out[chan] = full.astype(np.float32)
        t = _valid_f32_table(blk[256:512], 0, 150)
        if t is not None:
            out["VIS"] = t.astype(np.float32)
    if out:
        print(f"定标收集: {'/'.join(sorted(out))} 表可用"
              if "IR1" in out else "定标收集: 仅 VIS 表可用")
    else:
        print("定标收集: 文件内定标块无有效查表, IR 使用线性近似")
    return out


# ---------------- FY-2 投影 (自旋扫描视线角, 复用 AGRI 正向公式形态) ----------------
A_AXIS, E2 = fd.A_AXIS, fd.E2

def geo_to_px_fy2(lon, lat, H, dtheta, row0, col0, lon0):
    """经纬度 -> 像素坐标 (FY-2 星下点行列号来自文件段常数块)。返回 (col, row, visible)"""
    lam = np.radians(np.asarray(lon, dtype=np.float64) - lon0)
    phi = np.radians(np.asarray(lat, dtype=np.float64))
    r = A_AXIS * (1 - E2) / np.sqrt(1 - E2 * np.sin(phi) ** 2)
    phic = np.arctan((1 - E2) * np.tan(phi))
    x = r * np.cos(phic) * np.sin(lam)
    y = r * np.sin(phic)
    z = r * np.cos(phic) * np.cos(lam)
    vis = np.cos(phic) * np.cos(lam) > (A_AXIS / H) * 0.999
    col = col0 + np.arctan2(x, H - z) / dtheta
    row = row0 - np.arctan2(y, H - z) / dtheta
    return col, row, vis


def geom_of(hdr, chan, nom=False):
    """通道几何参数: (H, dtheta, row0, col0, lon0); nom=True 走 NOM HDF 头"""
    if nom:
        return geom_of_nom(hdr, chan)
    H = A_AXIS + hdr["sat_height"]
    dth = hdr["ir_sample_angle_nrad"] * 1e-9
    row0, col0 = hdr["ir1_center_row"], hdr["ir1_center_col"]
    if chan == "VIS":                      # VIS 分辨率 1/4, 星下点行列 x4
        dth /= 4.0
        row0, col0 = row0 * 4.0 - 2.5, col0 * 4.0 - 2.5
    return H, dth, row0, col0, hdr.get("sub_lon_deg", 105.0)


def add_map_fy2(img, hdr, chan, nom=False):
    """FY-2 地理叠加: 10° 经纬网 + 海岸线 + 国界 (复用 AGRI 数据与画线函数)"""
    H, dth, row0, col0, lon0 = geom_of(hdr, chan, nom)
    NET, COAST, BORDER, MAIN = (150, 135, 60), (255, 225, 70), (215, 175, 95), (240, 240, 240)
    pil = Image.fromarray(img)
    d = ImageDraw.Draw(pil)
    lats = np.arange(-89.0, 90.0, 1.0)
    lons = np.arange(-179.0, 180.0, 1.0)
    for lat in range(-80, 90, 10):
        c, r, v = geo_to_px_fy2(lons, np.full_like(lons, float(lat)),
                                H, dth, row0, col0, lon0)
        fd._draw_on_pil(d, c, r, v, MAIN if lat == 0 else NET)
    for lon in range(-170, 190, 10):
        c, r, v = geo_to_px_fy2(np.full_like(lats, float(lon)), lats,
                                H, dth, row0, col0, lon0)
        fd._draw_on_pil(d, c, r, v, MAIN if lon == round(lon0) else NET)
    shp = fd._data_path(fd.MAP_FILES["coast_shp"])
    if shp:
        for seg in fd.load_shp_polylines(shp):
            c, r, v = geo_to_px_fy2(seg[:, 0], seg[:, 1], H, dth, row0, col0, lon0)
            fd._draw_on_pil(d, c, r, v, COAST, width=3)
    bd = fd._data_path(fd.MAP_FILES["border_shp"])
    if bd:
        for seg in fd.load_shp_polylines(bd):
            c, r, v = geo_to_px_fy2(seg[:, 0], seg[:, 1], H, dth, row0, col0, lon0)
            fd._draw_on_pil(d, c, r, v, BORDER, width=2)
    return np.asarray(pil)


def draw_markers_fy2(img, markers, hdr, chan, nom=False):
    """FY-2 标点绘制 (复用 AGRI 标点画法)"""
    H, dth, row0, col0, lon0 = geom_of(hdr, chan, nom)
    pi = Image.fromarray(img).convert("RGB") if img.ndim == 2 else Image.fromarray(img)
    w, h = pi.size
    d = ImageDraw.Draw(pi)
    for name, lon, lat, color in markers:
        c, r, v = geo_to_px_fy2(np.array([float(lon)]), np.array([float(lat)]),
                                H, dth, row0, col0, lon0)
        if not v[0]:
            continue
        x, y = int(round(c[0])), int(round(r[0]))
        if not (0 <= x < w and 0 <= y < h):
            continue
        d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=tuple(color),
                  outline=(255, 255, 255), width=2)
        d.text((x + 10, y - 22), str(name), font=fd._load_font(19),
               fill=tuple(color), stroke_width=2, stroke_fill=(0, 0, 0))
    return np.asarray(pi)


def compute_cloud_fy2_svissr(path, thresh=270.0):
    """FY-2 SVISSR/CSV 云检测: IR1 (10.8um) 单通道阈值 (NOM HDF 由统一入口分发)"""
    img, hdr, _ = decode_channel(path, "IR1")
    tables = cal_tables(path, _svissr_mode(path))
    bt = calibrate(img, "IR1", hdr, tables)
    mask = bt < thresh
    print(f"云检测: IR1 BT<{thresh:.0f}K, 云像元占比 {mask.mean() * 100:.1f}%")
    return mask


def _svissr_mode(path):
    pr = probe(path)
    return pr.get("mode") or "eff"


# ---------------- 渲染 (GUI / CLI 共用, 形态对齐 fy4_decode.render_image) ----------------
def render_image(path, spec, ctx, do_color=False, do_bar=False, progress_cb=None):
    """渲染 FY-2 通道到内存。spec ∈ VIS/IR1/IR2/IR3/IR4 ('tc' 不支持)
    自动分发: NOM HDF 产品走 nom_render_image
    叠加顺序硬约束: 云 -> 地理 -> 标点 -> 色标条"""
    if spec == "tc":
        raise ValueError("FY-2 VISSR 无 0.47/0.65/0.825 波段, 不支持真彩色合成")
    if ctx.get("nom") or _is_nom_hdf(path):
        return nom_render_image(path, spec, ctx, do_color, do_bar)
    if isinstance(spec, int):                     # 通道号 (1~5) -> 通道名
        spec = next((c["name"] for c in CH_INFO if c["num"] == spec), None)
        if spec is None:
            raise ValueError(f"未知 FY-2 通道号: {spec}")
    chan = str(spec)
    info = next((c for c in CH_INFO if c["name"] == chan), None)
    if info is None:
        raise ValueError(f"未知 FY-2 通道: {chan}")
    img, hdr, _ = decode_channel(path, chan,
                                 progress_cb=_wrap_progress(chan, progress_cb))
    if chan == "VIS":
        kind = "VIS"
        v = img.astype(np.float32)
    else:
        v = calibrate(img, chan, hdr, ctx.get("cal_tables"))
        kind = "IR"
    fin = v[np.isfinite(v)]
    info_s = (f"范围 {np.nanmin(fin):.1f}~{np.nanmax(fin):.1f}" if fin.size else "空")
    do_map = ctx.get("geom_fy2") is not None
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
        if chan == "VIS":                 # VIS 分辨率为 IR 的 1/4, 掩膜上采样
            m4 = np.repeat(np.repeat(cloud, 4, axis=0), 4, axis=1)
            out = fd.overlay_cloud(out, m4)
        elif kind == "IR" and (do_color or do_map):
            out = fd.overlay_cloud_outline(out, cloud)
        else:
            out = fd.overlay_cloud(out, cloud)
    if do_map:
        hdr = ctx["geom_fy2"]
        out = add_map_fy2(out, hdr, chan)
        suffix += "_map"
    if markers:
        out = draw_markers_fy2(out, markers, hdr, chan)
    if kind == "IR" and do_color and do_bar:
        out = fd.add_colorbar(out)
        suffix += "_bar"
    tail = ("_cloud" if cloud is not None else "") + ("_mk" if markers else "")
    meta = {"name": chan, "kind": kind, "label": f"FY-2 {info['label']}",
            "info": info_s, "suffix": suffix, "tail": tail,
            "size": [int(out.shape[1]), int(out.shape[0])]}
    return out, meta


def _wrap_progress(chan, cb):
    """把 decode 行进度回调桥接到统一签名 (cur, total)"""
    if cb is None:
        return None
    return lambda cur, total: cb(chan, cur, total)


def prepare_context(path, do_cloud=False, do_map=False, markers=None):
    """FY-2 渲染上下文: 几何头 + 可选云掩膜 (NOM HDF 自动分发)"""
    if _is_nom_hdf(path):
        return nom_prepare_context(path, do_cloud, do_map, markers)
    hdr = read_header(path)
    ctx = {"geom_fy2": hdr if do_map or markers else None,
           "markers": markers, "cloud": None,
           "cal_tables": cal_tables(path, _svissr_mode(path))}
    if do_cloud:
        ctx["cloud"] = compute_cloud_fy2_svissr(path)
    return ctx


def default_outdir(path, root):
    if _is_nom_hdf(path):
        hdr = nom_read_header(path)
        return os.path.join(root, hdr.get("sat") or "FY-2",
                            hdr.get("stamp") or "UNKNOWN")
    pr = probe(path)
    sat = pr["sat"] or "FY-2"
    return os.path.join(root, sat, pr["stamp"] or "UNKNOWN")


def channel_catalog(path, info=None):
    if (info and info.get("fy2_mode") == "NOM") or _is_nom_hdf(path):
        return nom_channel_catalog(path)
    return [dict(c) for c in CH_INFO]


# ============ FY-2 NOM HDF 标称投影产品 (如 FY2H_FDI_ALL_NOM_*.hdf) ============
NOM_CH_INFO = [
    {"num": 1, "name": "VIS", "label": "VIS", "wave": "0.75", "ir": False,
     "desc": "可见光 0.55~0.90μm 反照率 (2288×2288 网格)"},
    {"num": 2, "name": "IR1", "label": "IR1", "wave": "10.8", "ir": True,
     "desc": "长波红外窗 10.3~11.3μm 亮温，看图首选/伪彩热度图"},
    {"num": 3, "name": "IR2", "label": "IR2", "wave": "12.0", "ir": True,
     "desc": "红外分裂窗 11.5~12.5μm 亮温"},
    {"num": 4, "name": "IR3", "label": "IR3", "wave": "6.75", "ir": True,
     "desc": "水汽 6.3~7.6μm 亮温"},
    {"num": 5, "name": "IR4", "label": "IR4", "wave": "3.75", "ir": True,
     "desc": "中波红外 3.5~4.0μm 亮温，火点/高温目标"},
    {"num": 6, "name": "VIS1KM", "label": "VIS-1.25km", "wave": "0.75", "ir": False,
     "desc": "可见光 1.25km 全分辨率 (9152×9152)"},
]

NOM_DS = {"VIS": ("NOMChannelVIS", "CALChannelVIS"),
          "IR1": ("NOMChannelIR1", "CALChannelIR1"),
          "IR2": ("NOMChannelIR2", "CALChannelIR2"),
          "IR3": ("NOMChannelIR3", "CALChannelIR3"),
          "IR4": ("NOMChannelIR4", "CALChannelIR4"),
          "VIS1KM": ("NOMChannelVIS1KM", "CALChannelVIS")}


def _is_nom_hdf(path):
    try:
        with h5py.File(path, "r") as f:
            return "NOMChannelIR1" in f
    except Exception:
        return False


def nom_read_header(path):
    """NomFileInfo 结构 → 几何/标识参数 (弧度制采样/步进角)"""
    hdr = {}
    with h5py.File(path, "r") as f:
        info = f["NomFileInfo"][0]
        sat = info["Satellite"]
        hdr["sat"] = (sat.decode("utf-8", "replace").strip("\x00 ")
                      if isinstance(sat, bytes) else str(sat).strip("\x00 "))
        hdr["sub_lon_deg"] = float(info["NOMCenterLon"])
        hdr["sub_lat_deg"] = float(info["NOMCenterLat"])
        hdr["sat_height"] = float(info["NOMSatHeight"])
        hdr["ea"] = float(info["EA"])
        hdr["sample_angle_rad"] = float(info["SamplingAngle"])
        hdr["step_angle_rad"] = float(info["SteppingAngle"])
        hdr["stamp"] = (f"{int(info['StartYear']):04d}{int(info['StartMonth']):02d}"
                        f"{int(info['StartDay']):02d}_{int(info['StartHour']):02d}"
                        f"{int(info['StartMinute']):02d}")
    hdr["geometry_ok"] = hdr["sat_height"] > 1e7
    return hdr


def geom_of_nom(hdr, name):
    """NOM 通道几何: (H, dtheta, row0, col0, lon0)"""
    H = hdr["ea"] + hdr["sat_height"]
    if name == "VIS1KM":
        return H, hdr["sample_angle_rad"], 4576.0, 4576.0, hdr["sub_lon_deg"]
    return H, hdr["step_angle_rad"], 1144.0, 1144.0, hdr["sub_lon_deg"]


def nom_channel_catalog(path, info=None):
    return [dict(c) for c in NOM_CH_INFO]


def nom_decode_channel(path, name):
    """NOM HDF 单通道解码 + 定标查表 → 物理量 (反照率% / 亮温K, 填充值 NaN)"""
    ds_name, lut_name = NOM_DS[name]
    with h5py.File(path, "r") as f:
        dn = f[ds_name][:]
        lut = np.asarray(f[lut_name][0], dtype=np.float64).ravel()
    val = np.full(dn.shape, np.nan, dtype=np.float64)
    fill = 255 if name.startswith("VIS") else 65535
    m = (dn != fill) & (dn < lut.size)
    lut_ok = np.where(lut < 0, np.nan, lut)
    val[m] = lut_ok[dn[m]]
    return val, nom_read_header(path)


def nom_prepare_context(path, do_cloud=False, do_map=False, markers=None):
    hdr = nom_read_header(path)
    ctx = {"nom": True, "geom_fy2": hdr if do_map or markers else None,
           "markers": markers, "cloud": None}
    if do_cloud:
        ctx["cloud"] = compute_cloud_fy2(path)
    return ctx


def compute_cloud_fy2(path, thresh=270.0):
    """FY-2 云检测: IR1 (10.8um) 单通道阈值 (自动兼容 NOM HDF / SVISSR / CSV)"""
    if _is_nom_hdf(path):
        bt, _ = nom_decode_channel(path, "IR1")
    else:
        img, hdr, _ = decode_channel(path, "IR1")
        bt = calibrate(img, "IR1", hdr)
    mask = bt < thresh
    print(f"云检测: IR1 BT<{thresh:.0f}K, 云像元占比 {np.nanmean(mask) * 100:.1f}%")
    return mask


def nom_render_image(path, spec, ctx, do_color=False, do_bar=False):
    """渲染 NOM HDF 通道。叠加顺序硬约束: 云 -> 地理 -> 标点 -> 色标条"""
    if isinstance(spec, int):
        spec = next((c["name"] for c in NOM_CH_INFO if c["num"] == spec), None)
        if spec is None:
            raise ValueError(f"未知 FY-2 NOM 通道号: {spec}")
    info = next((c for c in NOM_CH_INFO if c["name"] == str(spec)), None)
    if info is None:
        raise ValueError(f"未知 FY-2 NOM 通道: {spec}")
    chan = info["name"]
    v, hdr = nom_decode_channel(path, chan)
    kind = "IR" if info["ir"] else "VIS"
    fin = v[np.isfinite(v)]
    info_s = (f"范围 {np.nanmin(fin):.1f}~{np.nanmax(fin):.1f}" if fin.size else "空")
    do_map = ctx.get("geom_fy2") is not None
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
        out = add_map_fy2(out, hdr, chan, nom=True)
        suffix += "_map"
    if markers:
        out = draw_markers_fy2(out, markers, hdr, chan, nom=True)
    if kind == "IR" and do_color and do_bar:
        out = fd.add_colorbar(out)
        suffix += "_bar"
    tail = ("_cloud" if cloud is not None else "") + ("_mk" if markers else "")
    meta = {"name": chan, "kind": kind, "label": f"FY-2 {info['label']}",
            "info": info_s, "suffix": suffix, "tail": tail,
            "size": [int(out.shape[1]), int(out.shape[0])]}
    return out, meta
