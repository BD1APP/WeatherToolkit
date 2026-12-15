# -*- coding: utf-8 -*-
"""WeatherToolkit GUI 主入口 — pywebview 原生窗口 + Web 前端

职责:
  - 加载 ui/index.html (EdgeWebView2 渲染)
  - js_api 桥: 文件/目录原生对话框、数据源识别、通道目录、预览渲染、
    批量出图 (一键出图)、标点管理、IP 定位、输出设置持久化
  - 后台线程渲染 + evaluate_js 进度/日志事件推送
"""
import base64
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

import numpy as np
import webview

import fy4_decode as fd
import sat_registry as sr
from fy4_cities import CITY_LIST

HDF_EXTS = (".hdf", ".HDF", ".h5", ".H5", ".he5", ".HE5")

# 应用版本 — 单一真源。前端状态条经 get_version() 读取, 不再硬编码。
# 发布新版本时: 同步改这里 + build_installer.bat <版本号> + tag。
APP_VERSION = "4.3.0"
GITHUB_REPO = "BD1APP/WeatherToolkit"
_UPDATE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _appdata_dir():
    """用户数据目录 %APPDATA%\\WeatherToolkit (安装到 Program Files 后 exe 目录只读)"""
    root = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                        "WeatherToolkit")
    os.makedirs(root, exist_ok=True)
    return root


def _migrate_legacy():
    """旧版数据文件 (exe/源码同目录) → %APPDATA% 一次性迁移"""
    for name in ("fy4_settings.json", "fy4_markers.json"):
        old = os.path.join(_base_dir(), name)
        new = os.path.join(_appdata_dir(), name)
        if os.path.isfile(old) and not os.path.isfile(new):
            try:
                shutil.copyfile(old, new)
            except Exception:
                pass


def _ui_path():
    cands = []
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(sys._MEIPASS, "ui"))
    cands.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui"))
    for p in cands:
        if os.path.isfile(os.path.join(p, "index.html")):
            return p
    return None


def _settings_file():
    return os.path.join(_appdata_dir(), "fy4_settings.json")

DEFAULT_SETTINGS = {"out_mode": "downloads", "custom_dir": "", "geo_file": ""}


class _LogCapture:
    """print 流 -> 前端日志事件 + 控制台"""

    def __init__(self, api):
        self.api = api
        self._buf = ""

    def write(self, s):
        if not s:
            return
        try:
            sys.__stdout__.write(s)
        except Exception:
            pass
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line.strip():
                self.api._push_log(line)

    def flush(self):
        pass


class Api:
    """js_api 桥 (pywebview 在后台线程中调用各方法)"""

    def __init__(self):
        self._window = None    # 下划线开头: 避开 pywebview 桥对 Api 属性的递归枚举
        self.busy = False
        self.lock = threading.Lock()
        self._ctx_cache = {}      # 渲染上下文缓存 (path+叠加要素 -> ctx)
        self._layer_cache = {}    # 图层全分辨率 RGBA (多图层叠加导出用)
        self._layer_info = {}     # key -> (sat, stamp) 图层导出分目录用
        self._mode_cache = {}     # 模式表缓存 (path -> modes)
        self._map_cache = {}      # 底图/海岸线 b64 缓存
        # 日志队列: 聚合后 300ms 批量推送, 避免逐行 evaluate_js 洪泛 UI 线程
        self._logq = []
        self._loglock = threading.Lock()
        threading.Thread(target=self._log_flusher, daemon=True).start()

    def _log_flusher(self):
        while True:
            time.sleep(0.3)
            with self._loglock:
                if not self._logq:
                    continue
                lines = self._logq
                self._logq = []
            self._push("log_batch", lines=lines[:80])   # 单次上限防超长
            if len(lines) > 80:
                rest = lines[80:]
                time.sleep(0.3)
                self._push("log_batch", lines=rest[:80])

    # ---------------- 事件 ----------------
    def _push(self, type_, **kw):
        payload = {"type": type_}
        payload.update(kw)
        try:
            self._window.evaluate_js(
                f"window.App&&App.onEvent({json.dumps(payload, ensure_ascii=False)})")
        except Exception:
            pass

    def _push_log(self, text):
        with self._loglock:
            self._logq.append(text)

    def _push_progress(self, task, label, cur, total):
        self._push("progress", task=task, label=label, cur=cur, total=total)

    # ---------------- 工具 ----------------
    def _composite_outdir(self, order):
        """多图层合成导出目录: <根>/<参与卫星>/<最新观测时间>/ 两层子结构"""
        sats, stamps = [], []
        for k in order or []:
            inf = self._layer_info.get(k)
            if not inf:
                continue
            if inf[0] and inf[0] not in sats:
                sats.append(inf[0])
            if inf[1]:
                stamps.append(inf[1])
        st = self._load_settings()
        if st.get("out_mode") == "custom" and st.get("custom_dir"):
            base = st["custom_dir"]
        else:
            base = fd.downloads_dir()
        if not sats:
            return os.path.join(base, "多图层合成")
        return os.path.join(base, "+".join(sats),
                            max(stamps) if stamps else "未知时间")

    def _resolve_outdir(self, path, info, settings=None):
        import fy2_svisr
        import fy3_mersi
        st = settings or self._load_settings()
        mode = st.get("out_mode", "pictures")
        if mode == "downloads":
            base = fd.downloads_dir()
        elif mode == "custom" and st.get("custom_dir"):
            base = st["custom_dir"]
        else:
            base = None                      # FY4 默认根 (FY4_OUT_ROOT / 图片\FY4)
        kind = info.get("kind")
        if kind == "FY4":
            return fd.default_outdir(path, base)
        if kind == "FY2":
            return fy2_svisr.default_outdir(path, base or fd.OUT_ROOT)
        if kind == "FY3":
            return fy3_mersi.default_outdir(path, base or fd.OUT_ROOT)
        if kind == "GK2A":
            import gk2a_ingest
            return gk2a_ingest.default_outdir(path, base or fd.OUT_ROOT)
        return os.path.join(base or fd.OUT_ROOT, info.get("sat", "UNKNOWN"))

    def _prepare_ctx(self, path, info, opts, progress_task="render"):
        """按数据源类型准备渲染上下文 (叠加要素一次性), 结果按要素组合缓存"""
        key = self._ctx_key(path, opts)
        cached = self._ctx_cache.get(key)
        if cached is not None:
            return cached
        import fy2_svisr
        import fy3_mersi
        kind = info["kind"]
        do_cloud = bool(opts.get("cloud"))
        do_map = bool(opts.get("map"))
        markers = opts.get("markers") or None
        geo_file = (self._load_settings().get("geo_file") or "").strip()
        if kind == "FY4":
            ctx = fd.prepare_context(path, do_cloud, do_map, markers)
        elif kind == "FY2":
            ctx = fy2_svisr.prepare_context(path, do_cloud, do_map, markers)
        elif kind == "FY3":
            ctx = fy3_mersi.prepare_context(path, do_cloud, do_map, markers,
                                            geo_file=geo_file or None)
        elif kind == "GK2A":
            import gk2a_ingest
            ctx = gk2a_ingest.prepare_context(path, do_cloud, do_map, markers)
        else:
            raise ValueError(f"不支持的数据源类型: {kind}")
        if len(self._ctx_cache) > 6:
            self._ctx_cache.clear()
        self._ctx_cache[key] = ctx
        return ctx

    def _ctx_key(self, path, opts):
        mk = opts.get("markers") or None
        if mk:
            mk = tuple((str(m[0]), float(m[1]), float(m[2]), tuple(m[3]))
                       for m in mk)
        geo = (self._load_settings().get("geo_file") or "").strip()
        return (path, bool(opts.get("cloud")), bool(opts.get("map")), geo, mk)

    def _render_one(self, path, info, spec, ctx, opts, progress_cb=None):
        """单张渲染, 返回 (img, meta)。spec: 'tc' / int 通道 / 'FY2:IR1' 样式已统一为 int+name"""
        import fy2_svisr
        import fy3_mersi
        kind = info["kind"]
        do_color = bool(opts.get("ir_color"))
        do_bar = bool(opts.get("bar"))
        if kind == "FY4":
            return fd.render_image(path, spec, ctx, do_color, do_bar)
        if kind == "FY2":
            return fy2_svisr.render_image(path, spec, ctx, do_color, do_bar,
                                          progress_cb=progress_cb)
        if kind == "FY3":
            return fy3_mersi.render_image(path, spec, ctx, do_color, do_bar)
        if kind == "GK2A":
            import gk2a_ingest
            return gk2a_ingest.render_image(path, spec, ctx, do_color, do_bar)
        raise ValueError(f"不支持的数据源类型: {kind}")

    def _capture_logs(self):
        return _LogCapture(self)

    # ---------------- 对话框 ----------------
    def select_file(self):
        res = self._window.create_file_dialog(
            webview.OPEN_DIALOG, allow_multiple=False,
            file_types=("气象卫星数据文件 (*.hdf;*.HDF;*.h5;*.H5;*.he5;*.HE5;*.dat;*.DAT;*.VISSR;*.pgm;*.PGM;*.pbm;*.PBM)",
                        "所有文件 (*.*)"))
        if res:
            p = res[0] if isinstance(res, (list, tuple)) else res
            return {"ok": True, "path": p}
        return {"ok": False}

    def select_dir(self):
        res = self._window.create_file_dialog(webview.FOLDER_DIALOG)
        if res:
            p = res[0] if isinstance(res, (list, tuple)) else res
            return {"ok": True, "path": p}
        return {"ok": False}

    # ---------------- 文件加载 ----------------
    def load_file(self, path):
        import fy3_mersi
        path = (path or "").strip()
        if not path or not os.path.isfile(path):
            return {"ok": False, "msg": "文件不存在"}
        try:
            info = sr.detect(path)
        except Exception as e:
            return {"ok": False, "msg": f"识别失败: {type(e).__name__}: {e}"}
        if info.get("kind") is None:
            hrpt = fy3_mersi.probe_hrpt(path)
            msg = ("无法识别的数据源。支持: FY-4 AGRI L1 NOM HDF / "
                   "FY-3 MERSI L1 HDF / FY-2 S-VISSR·CSV·NOM HDF / "
                   "GK-2A LRIT 图像 (含 product.cbor)。")
            if hrpt.get("ok"):
                msg = "HRPT 原始流: " + hrpt["msg"]
            elif hrpt.get("msg"):
                msg += " (" + hrpt["msg"] + ")"
            return {"ok": False, "msg": msg, "info": info}
        if info.get("nav_only"):
            return {"ok": False,
                    "msg": (f"{info.get('sat')} 该文件为纯导航 GEO 产品 "
                            "(仅含 LineNumber/ColumnNumber 定位数据组, 无图像通道)。"
                            "请订购 FDI/NOM 图像产品 (文件名含 FDI- 或含 Data/NOMChannel 组)。"),
                    "info": {k: v for k, v in info.items() if k != "path"}}
        try:
            channels = sr.channel_catalog(path, info)
            groups = sr.scenario_catalog(channels)
            composites = sr.composite_support(channels, info.get("kind"))
        except Exception as e:
            return {"ok": False, "msg": f"通道目录构建失败: {e}", "info": info}
        outdir = self._resolve_outdir(path, info)
        payload = {"ok": True, "info": {k: v for k, v in info.items()
                                        if k != "path"},
                   "channels": channels, "groups": groups,
                   "composites": composites, "outdir": outdir}
        self._push_log(f"已识别: {info.get('sat')} {info.get('instrument')} "
                       f"[{info.get('kind')}] 观测 {info.get('stamp')}, "
                       f"通道 {len(channels)} 个")
        return payload

    # ---------------- 预览 ----------------
    def render_preview(self, path, spec, opts):
        with self.lock:
            if self.busy:
                return {"ok": False, "busy": True, "msg": "任务进行中"}
            self.busy = True
        try:
            info = sr.detect(path)
            if info.get("kind") is None:
                return {"ok": False, "msg": "无法识别的数据源"}
            self._push("render_state", state="start", label=str(spec))
            cap = self._capture_logs()
            old = sys.stdout
            sys.stdout = cap
            try:
                ctx = self._prepare_ctx(path, info, opts)
                cb = (lambda chan, cur, total:
                      self._push_progress("render", f"解码 {chan}", cur, total))
                img, meta = self._render_one(path, info, spec, ctx, opts,
                                             progress_cb=cb)
            finally:
                sys.stdout = old
            b64 = base64.b64encode(fd.image_bytes(img, max_px=1600)).decode()
            self._push("render_state", state="done")
            return {"ok": True, "image": "data:image/png;base64," + b64,
                    "meta": meta}
        except Exception as e:
            self._push("render_state", state="error", msg=str(e))
            return {"ok": False, "msg": f"{type(e).__name__}: {e}"}
        finally:
            self.busy = False

    # ---------------- 一键出图 / 批量导出 ----------------
    def export_batch(self, path, specs, opts, outdir=None):
        """specs: [{'spec': int|'tc', 'color': bool}]。后台线程执行, 逐张推送进度"""
        with self.lock:
            if self.busy:
                return {"ok": False, "busy": True, "msg": "任务进行中"}
            self.busy = True
        threading.Thread(target=self._export_job, daemon=True,
                         args=(path, specs, opts, outdir)).start()
        return {"ok": True}

    def _export_job(self, path, specs, opts, outdir):
        done, failed = 0, []
        try:
            info = sr.detect(path)
            if info.get("kind") is None:
                raise ValueError("无法识别的数据源")
            outdir = outdir or self._resolve_outdir(path, info)
            cap = self._capture_logs()
            old = sys.stdout
            sys.stdout = cap
            try:
                ctx = self._prepare_ctx(path, info, opts)
                total = len(specs)
                base = os.path.basename(path).split(".")[0]
                for i, sp in enumerate(specs):
                    spec = sp["spec"]
                    sp_opts = dict(opts)
                    if sp.get("color"):
                        sp_opts["ir_color"] = True
                        sp_opts["bar"] = True
                    cb = (lambda chan, cur, total_n:
                          self._push_progress("decode", f"解码 {chan}", cur, total_n))
                    img, meta = self._render_one(path, info, spec, ctx, sp_opts,
                                                 progress_cb=cb)
                    if sp.get("cmap") and img.ndim == 2:
                        import colormaps
                        img = colormaps.apply(img, sp["cmap"])
                        meta = dict(meta)
                        meta["suffix"] += "_" + str(sp["cmap"])
                    out = fd.save_rendered(outdir, base, img, meta)
                    done += 1
                    self._push_progress("export", os.path.basename(out), i + 1, total)
                    self._push_log(f"[{i + 1}/{total}] {meta['label']} -> {out}")
            finally:
                sys.stdout = old
            self._push("export_done", ok=True, done=done, failed=failed,
                       outdir=outdir, total=len(specs))
        except Exception as e:
            self._push_log(f"!! 导出中断: {type(e).__name__}: {e}")
            self._push("export_done", ok=False, done=done, failed=failed,
                       msg=f"{type(e).__name__}: {e}", total=len(specs))
        finally:
            self.busy = False

    def export_plan(self, path):
        """一键出图计划: 全通道 + 条件允许附加 真彩色 + 红外伪彩热度图"""
        info = sr.detect(path)
        if info.get("kind") is None:
            return {"ok": False, "msg": "无法识别的数据源"}
        channels = sr.channel_catalog(path, info)
        comp = sr.composite_support(channels, info.get("kind"))
        specs = [{"spec": c["num"], "color": False} for c in channels]
        extra = []
        if comp["truecolor"]:
            extra.append({"spec": "tc", "color": False})
        if comp["ir_color"]:
            extra.append({"spec": comp["ir_channel"], "color": True,
                          "title": "热度图"})
        if not comp["truecolor"]:
            self._push_log("本数据源缺少 0.47/0.65/0.825 波段, 一键出图跳过真彩色")
        return {"ok": True, "specs": specs + extra,
                "composites": comp,
                "outdir": self._resolve_outdir(path, info)}

    # ---------------- 可视化数据 (标签1) ----------------
    def mode_catalog(self, path):
        """标签1模式表: 云图/温度/水汽/真彩色 (按数据源自适应)"""
        try:
            modes = self._mode_cache.get(path)
            if modes is None:
                info = sr.detect(path)
                if info.get("kind") is None:
                    return {"ok": False, "msg": "无法识别的数据源"}
                modes = sr.mode_catalog(path, info)
                if len(self._mode_cache) > 12:
                    self._mode_cache.clear()
                self._mode_cache[path] = modes
            return {"ok": True, "modes": modes}
        except Exception as e:
            return {"ok": False, "msg": f"{type(e).__name__}: {e}"}

    def _draw_map_for(self, kind, path, img, ctx, meta):
        """在 (RGB) 图像上绘制地理叠加 (各卫星分发)"""
        import fy2_svisr
        import fy3_mersi
        try:
            if kind == "FY4":
                geom = ctx.get("geom") or fd.get_geom(path)
                H, dth, lon0 = geom
                return fd.add_map(img, H, dth, img.shape[0], lon0)
            if kind == "FY2":
                hdr = ctx.get("geom_fy2")
                if hdr is None:
                    hdr = (fy2_svisr.nom_read_header(path)
                           if fy2_svisr._is_nom_hdf(path)
                           else fy2_svisr.read_header(path))
                return fy2_svisr.add_map_fy2(img, hdr, meta.get("name"),
                                             nom=bool(ctx.get("nom")))
            if kind == "FY3":
                geo = ctx.get("geo")
                if geo is None:
                    geo_file = (self._load_settings().get("geo_file")
                                or "").strip() or None
                    geo = fy3_mersi._geo_grid(path, geo_file)
                if geo is None:
                    return img
                return fy3_mersi.add_map_fy3(img, geo)
            if kind == "GK2A":
                import gk2a_ingest
                proj = ctx.get("proj")
                if proj is None:
                    proj = gk2a_ingest.load_product(path).get("proj")
                if proj is None:
                    return img
                return gk2a_ingest.add_map_gk2a(img, proj)
        except Exception as e:
            self._push_log(f"!! 地理叠加失败: {type(e).__name__}: {e}")
        return img

    def _draw_cities(self, kind, path, img, ctx, meta):
        """城市点叠加: GEO 卫星按盘面投影画点 (FY-3 granule 不支持)"""
        if kind == "FY3":
            return img
        try:
            import fy4_cities
            from PIL import Image as PILImage, ImageDraw
            pil = PILImage.fromarray(img)
            d = ImageDraw.Draw(pil)
            h, w = img.shape[:2]
            if kind == "FY4":
                geom = ctx.get("geom") or fd.get_geom(path)
                H, dth, lon0 = geom
                proj = lambda lon, lat: fd.geo_to_px(lon, lat, H, dth, h, lon0)
            elif kind == "FY2":
                import fy2_svisr as f2
                hdr = ctx.get("geom_fy2")
                if hdr is None:
                    hdr = (f2.nom_read_header(path) if f2._is_nom_hdf(path)
                           else f2.read_header(path))
                H, dth, row0, col0, lon0 = f2.geom_of(
                    hdr, meta.get("name"), nom=bool(ctx.get("nom")))
                proj = lambda lon, lat: f2.geo_to_px_fy2(
                    lon, lat, H, dth, row0, col0, lon0)
            elif kind == "GK2A":
                import gk2a_ingest as gk
                proj_p = ctx.get("proj") or gk.load_product(path).get("proj")
                if proj_p is None:
                    return img
                proj = lambda lon, lat: gk.ll_to_px_gk2a(lon, lat, proj_p)
            else:
                return img
            r = max(1, h // 1000)
            for _nm, _adm, lon, lat in fy4_cities.CITY_LIST:
                try:
                    c, rr, vis = proj(float(lon), float(lat))
                except Exception:
                    continue
                if not vis[0]:
                    continue
                x, y = int(round(c[0])), int(round(rr[0]))
                if 0 <= x < w and 0 <= y < h:
                    d.ellipse([x - r, y - r, x + r, y + r],
                              fill=(111, 189, 208),
                              outline=(20, 30, 38), width=1)
            return np.asarray(pil)
        except Exception as e:
            self._push_log(f"!! 城市点失败: {type(e).__name__}: {e}")
            return img

    def render_mode_preview(self, path, mode, opts):
        """标签1模式预览: mode ∈ cloud/temp/vapor/tc; 默认叠加地理要素"""
        with self.lock:
            if self.busy:
                return {"ok": False, "busy": True, "msg": "任务进行中"}
            self.busy = True
        try:
            info = sr.detect(path)
            if info.get("kind") is None:
                return {"ok": False, "msg": "无法识别的数据源"}
            cap = self._capture_logs()
            old = sys.stdout
            sys.stdout = cap
            try:
                cmap = None
                if mode == "tc":
                    spec = "tc"
                else:
                    modes = sr.mode_catalog(path, info)
                    m = next((x for x in modes if x["id"] == mode), None)
                    if m is None:
                        return {"ok": False, "msg": "当前数据源不支持该模式"}
                    spec, cmap, label = m["spec"], mode, m["label"]
                do_map = bool(opts.get("map", True))
                ctx = self._prepare_ctx(path, info,
                                        {"map": do_map, "cloud": False,
                                         "markers": None})
                rc = dict(ctx)                      # 纯渲染 (几何键置空防内部叠加)
                rc["geom"] = rc["geom_fy2"] = rc["proj"] = rc["geo"] = None
                img, meta = self._render_one(
                    path, info, spec, rc, {"ir_color": False, "bar": False})
                if cmap and img.ndim == 2:
                    import colormaps
                    img = colormaps.apply(img, cmap)
                elif img.ndim == 2:
                    img = np.dstack([img] * 3)
                if do_map:
                    img = self._draw_map_for(info["kind"], path, img,
                                             ctx, meta)
                if opts.get("city"):
                    img = self._draw_cities(info["kind"], path, img,
                                            ctx, meta)
            finally:
                sys.stdout = old
            b64 = base64.b64encode(fd.image_bytes(img, max_px=1800)).decode()
            label = (label if cmap else ("真彩色" if mode == "tc" else
                    (meta.get("label") or "")))
            return {"ok": True, "image": "data:image/png;base64," + b64,
                    "meta": {"label": label, "kind": meta.get("kind"),
                             "info": meta.get("info")}}
        except Exception as e:
            return {"ok": False, "msg": f"{type(e).__name__}: {e}"}
        finally:
            self.busy = False

    # ---------------- 多帧 GIF (标签3) ----------------
    def select_files(self):
        res = self._window.create_file_dialog(
            webview.OPEN_DIALOG, allow_multiple=True,
            file_types=("气象卫星数据文件 (*.hdf;*.HDF;*.h5;*.H5;*.he5;*.HE5;*.dat;*.DAT;*.VISSR;*.pgm;*.PGM)",
                        "所有文件 (*.*)"))
        if res:
            return {"ok": True, "paths": list(res)}
        return {"ok": False}

    def _identify_asset(self, p):
        """识别单个文件 → 资产 dict 或 None"""
        try:
            info = sr.detect(p)
        except Exception:
            return None
        if info.get("kind") is None or info.get("nav_only"):
            return None
        return {"key": p, "path": p,
                "sat": info.get("sat") or "?",
                "kind": info.get("kind"),
                "orbit": sr.satellite_class(info.get("kind")),
                "stamp": info.get("stamp") or "",
                "size_mb": info.get("size_mb")}

    def load_files(self, paths):
        """批量识别 (多帧/多图层导入) → 资产列表; 路径为目录时递归枚举全部文件"""
        expanded = []
        for p in paths or []:
            if os.path.isdir(p):
                for root, _dirs, files in os.walk(p):
                    expanded.extend(os.path.join(root, f) for f in files)
            else:
                expanded.append(p)
        out = []
        for p in expanded:
            a = self._identify_asset(p)
            if a:
                out.append(a)
        out.sort(key=lambda a: a["stamp"])
        return {"ok": True, "assets": out}

    def select_save_file(self, default_name="output.gif"):
        """保存文件对话框 (GIF 导出位置)"""
        res = self._window.create_file_dialog(
            webview.SAVE_DIALOG, save_filename=default_name)
        if res:
            p = res if isinstance(res, str) else res[0]
            return {"ok": True, "path": p}
        return {"ok": False}

    def build_gif(self, paths, spec, cmap, delay_ms, out_path=None, opts=None):
        """多帧 GIF: 后台线程逐帧渲染 → 编码; 事件 gif_frame/gif_done"""
        with self.lock:
            if self.busy:
                return {"ok": False, "busy": True, "msg": "任务进行中"}
            self.busy = True
        threading.Thread(target=self._gif_job, daemon=True,
                         args=(paths, spec, cmap, delay_ms, out_path,
                               opts or {})).start()
        return {"ok": True}

    def render_frames(self, paths, spec, cmap, delay_ms=300, opts=None):
        """仅渲染帧 (预览动画用, 不编码落盘); 事件 gif_frame/gif_done(preview)"""
        with self.lock:
            if self.busy:
                return {"ok": False, "busy": True, "msg": "任务进行中"}
            self.busy = True
        threading.Thread(target=self._frames_job, daemon=True,
                         args=(paths, spec, cmap, delay_ms, opts or {})).start()
        return {"ok": True}

    def _render_frame_list(self, paths, spec, cmap, max_px, opts=None):
        """公共: 逐帧渲染 → PIL 帧列表 (事件推送 gif_frame); opts: map/city 叠加"""
        opts = opts or {}
        import gif_build
        frames = []
        paths = sorted(paths or [],
                       key=lambda p: (sr.detect(p).get("stamp") or ""))
        if not paths:
            raise ValueError("无有效文件")
        total = len(paths)
        cap = self._capture_logs()
        old = sys.stdout
        sys.stdout = cap
        try:
            for i, p in enumerate(paths):
                info = sr.detect(p)
                ctx = self._prepare_ctx(p, info,
                                        {"map": bool(opts.get("map")),
                                         "cloud": False, "markers": None})
                img, meta = self._render_one(
                    p, info, spec, ctx, {"ir_color": False, "bar": False})
                if opts.get("city"):
                    img = self._draw_cities(info["kind"], p, img, ctx, meta)
                if cmap and cmap not in ("gray", None) and img.ndim == 2:
                    import colormaps
                    img = colormaps.apply(img, cmap)
                fr = gif_build.frame_png(img, max_px=max_px)
                frames.append(fr)
                self._push_progress("gif", f"帧 {i + 1}/{total}", i + 1, total)
                pv = fr.copy()
                pv.thumbnail((720, 720))
                buf = io.BytesIO()
                pv.save(buf, "PNG")
                b64 = base64.b64encode(buf.getvalue()).decode()
                self._push("gif_frame", index=i, total=total,
                           image="data:image/png;base64," + b64)
                time.sleep(0.06)     # 让 UI 线程消化帧图, 防止未响应
        finally:
            sys.stdout = old
        return frames, paths

    def _frames_job(self, paths, spec, cmap, delay_ms, opts=None):
        try:
            frames, _ = self._render_frame_list(paths, spec, cmap, 900, opts)
            self._push("gif_done", ok=True, preview=True, frames=len(frames),
                       delay=int(delay_ms or 300))
            self._push_log(f"帧渲染完成 ({len(frames)} 帧), 预览动画就绪")
        except Exception as e:
            self._push_log(f"!! 帧渲染中断: {type(e).__name__}: {e}")
            self._push("gif_done", ok=False, preview=True,
                       msg=f"{type(e).__name__}: {e}", frames=0)
        finally:
            self.busy = False

    def _gif_job(self, paths, spec, cmap, delay_ms, out_path, opts=None):
        import gif_build
        done = 0
        try:
            frames, paths = self._render_frame_list(paths, spec, cmap, 1400,
                                                    opts)
            done = len(frames)
            base = os.path.basename(paths[0]).split(".")[0]
            n = os.path.basename(paths[-1]).split(".")[0]
            if not out_path:
                outdir = self._resolve_outdir(paths[0], sr.detect(paths[0]))
                out_path = os.path.join(outdir, f"{base}_to_{n}_gif.gif")
            os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
            gif_build.encode_gif(frames, out_path, delay_ms)
            self._push("gif_done", ok=True, path=out_path, frames=len(frames))
            self._push_log(f"GIF 已生成 ({len(frames)} 帧) -> {out_path}")
        except Exception as e:
            self._push_log(f"!! GIF 生成中断: {type(e).__name__}: {e}")
            self._push("gif_done", ok=False, msg=f"{type(e).__name__}: {e}",
                       frames=done)
        finally:
            self.busy = False

    # ---------------- 多图层叠加 (标签4) ----------------
    def map_base(self):
        """全球深色底图 (缓存)"""
        if "base" not in self._map_cache:
            import map_composite as mc
            b64 = base64.b64encode(fd.image_bytes(mc.base_map())).decode()
            self._map_cache["base"] = "data:image/png;base64," + b64
        return {"ok": True, "image": self._map_cache["base"],
                "size": [2048, 1024]}

    def map_coast(self, show_borders=True, show_grid=True):
        """海岸线/国界/经纬网透明叠加层 (缓存)"""
        key = ("coast", bool(show_borders), bool(show_grid))
        if key not in self._map_cache:
            import map_composite as mc
            b64 = base64.b64encode(
                fd.image_bytes(mc.coastline_layer(key[1], key[2]))).decode()
            self._map_cache[key] = "data:image/png;base64," + b64
        return {"ok": True, "image": self._map_cache[key]}

    def flatten_layer(self, path, spec, mode, opts):
        """单图层拉平: 返回分段层图 b64 + 经纬包围盒 (全分辨率缓存供导出)"""
        with self.lock:
            if self.busy:
                return {"ok": False, "busy": True, "msg": "任务进行中"}
            self.busy = True
        try:
            import map_composite as mc
            info = sr.detect(path)
            kind = info["kind"]
            if kind is None:
                return {"ok": False, "msg": "无法识别的数据源"}
            if spec is None:            # 推荐模式: 按模式解析默认通道
                if mode == "tc":
                    spec = "tc"
                else:
                    modes = sr.mode_catalog(path, info)
                    spec = modes[0]["spec"] if modes else None
                if spec is None:
                    return {"ok": False,
                            "msg": "无可用推荐通道, 请右键手动选择"}
            cap = self._capture_logs()
            old = sys.stdout
            sys.stdout = cap
            try:
                ctx = self._prepare_ctx(path, info,
                                        {"map": True, "cloud": False,
                                         "markers": None})
                if kind == "FY3":
                    geo_file = (self._load_settings().get("geo_file")
                                or "").strip() or None
                    segs = [mc.flatten_fy3(path, spec, mode, ctx, geo_file)]
                else:
                    segs = mc.flatten_geo(kind, path, spec, mode, ctx)
            finally:
                sys.stdout = old
            key = f"{path}|{spec}|{mode}"
            self._layer_cache[key] = segs
            self._layer_info[key] = (info.get("sat") or "UNKNOWN",
                                     info.get("stamp") or "")
            if len(self._layer_cache) > 12:
                old_key = next(iter(self._layer_cache))
                self._layer_cache.pop(old_key)
                self._layer_info.pop(old_key, None)
            out = []
            for tile, bounds, meta in segs:
                b64 = base64.b64encode(fd.image_bytes(tile)).decode()
                out.append({"image": "data:image/png;base64," + b64,
                            "bounds": bounds})
            return {"ok": True, "key": key, "segments": out,
                    "meta": {"sat": info.get("sat"), "stamp": info.get("stamp"),
                             "kind": kind,
                             "label": segs[0][2].get("label")}}
        except Exception as e:
            return {"ok": False, "msg": f"{type(e).__name__}: {e}"}
        finally:
            self.busy = False

    def export_layers(self, order, outdir=None, show_coast=True,
                      show_borders=True, show_grid=True):
        """按 z 序 (低→高) 合成可见图层 + 海岸线 → 全分辨率 PNG (后台)"""
        with self.lock:
            if self.busy:
                return {"ok": False, "busy": True, "msg": "任务进行中"}
            self.busy = True
        threading.Thread(target=self._layers_export_job, daemon=True,
                         args=(order, outdir, show_coast, show_borders,
                               show_grid)).start()
        return {"ok": True}

    def _layers_export_job(self, order, outdir, show_coast, show_borders,
                           show_grid):
        import map_composite as mc
        try:
            cap = self._capture_logs()
            old = sys.stdout
            sys.stdout = cap
            try:
                layers = []
                for k in order:
                    if k not in self._layer_cache:
                        continue
                    for tile, bounds, _meta in self._layer_cache[k]:
                        x0, y0, x1, y1 = mc.bounds_px_rect(bounds)
                        layers.append((tile, x0, y0, x1, y1))
                if not layers:
                    raise ValueError("无可见图层")
                coast = (mc.coastline_layer(show_borders, show_grid)
                         if show_coast else None)
                comp = mc.compose_stack(layers, coast)
                outdir = outdir or self._composite_outdir(order)
                os.makedirs(outdir, exist_ok=True)
                out = os.path.join(outdir,
                                   f"layers_composite_{len(layers)}.png")
                fd._save_rgb(out, comp)
                self._push_progress("export", os.path.basename(out), 1, 1)
                self._push_log(f"图层合成 -> {out}")
            finally:
                sys.stdout = old
            self._push("export_done", ok=True, done=1, failed=[],
                       outdir=outdir, total=1)
        except Exception as e:
            self._push_log(f"!! 图层合成中断: {type(e).__name__}: {e}")
            self._push("export_done", ok=False, done=0, failed=[],
                       msg=str(e), total=1)
        finally:
            self.busy = False

    # ---------------- 单图导出 (顶部导出按钮) ----------------
    def export_single(self, path, spec, opts, cmap=None, outdir=None):
        """导出当前预览 spec 全分辨率单图 (支持模式色表)"""
        sp = {"spec": spec}
        if cmap and cmap != "gray":
            sp["cmap"] = cmap
        return self.export_batch(path, [sp], opts, outdir)

    # ---------------- 标点 ----------------
    def get_markers(self):
        return {"ok": True,
                "markers": [{"name": n, "lon": lo, "lat": la,
                             "color": list(c)} for n, lo, la, c in fd.load_markers()]}

    def add_marker(self, name, lon, lat, color):
        try:
            lo, la = float(lon), float(lat)
        except (TypeError, ValueError):
            return {"ok": False, "msg": "经纬度格式错误"}
        if not (-180 <= lo <= 180 and -90 <= la <= 90):
            return {"ok": False, "msg": "经纬度范围: ±180 / ±90"}
        markers = fd.load_markers()
        rgb = tuple(int(c) for c in (color or (255, 60, 60)))
        markers.append((str(name or "P"), lo, la, rgb))
        fd.save_markers(markers)
        self._push_log(f"已添加标点: {name} ({lo:.2f}, {la:.2f})")
        return {"ok": True}

    def del_marker(self, index):
        markers = fd.load_markers()
        try:
            i = int(index)
            name = markers.pop(i)[0]
        except (IndexError, ValueError):
            return {"ok": False, "msg": "索引无效"}
        fd.save_markers(markers)
        self._push_log(f"已删除标点: {name}")
        return {"ok": True}

    def get_cities(self):
        return {"ok": True,
                "cities": [{"name": n, "admin": a, "lon": lo, "lat": la}
                           for n, a, lo, la in CITY_LIST]}

    def locate_ip(self):
        try:
            req = urllib.request.Request(
                "http://ip-api.com/json/?fields=status,city,lat,lon",
                headers={"User-Agent": "Mozilla/5.0"})
            data = json.loads(urllib.request.urlopen(req, timeout=8).read().decode())
            if data.get("status") == "success":
                return {"ok": True, "city": data.get("city"),
                        "lon": data["lon"], "lat": data["lat"]}
            return {"ok": False, "msg": "IP 定位失败"}
        except Exception as e:
            return {"ok": False, "msg": f"IP 定位失败: {e}"}

    # ---------------- 版本与更新 ----------------
    def get_version(self):
        """当前版本 (前端状态条显示, 避免硬编码)"""
        return {"ok": True, "version": APP_VERSION, "repo": GITHUB_REPO}

    def _latest_release(self):
        """查询 GitHub 最新 Release, 返回 (tag, notes, setup_url, size_mb)"""
        req = urllib.request.Request(_UPDATE_API,
                                     headers={"User-Agent": "WeatherToolkit-Updater",
                                              "Accept": "application/vnd.github+json"})
        data = json.loads(urllib.request.urlopen(req, timeout=15).read().decode())
        tag = data.get("tag_name") or ""
        setup = None
        for a in data.get("assets", []):
            n = a.get("name", "").lower()
            if n.startswith("weathertoolkit-setup-") and n.endswith(".exe"):
                setup = a
                break
        if not setup:
            raise ValueError("最新 Release 未找到 Windows 安装包")
        return (tag.lstrip("v"), data.get("body") or "",
                setup["browser_download_url"], setup.get("size", 0) / 1048576.0)

    def check_update(self):
        """检查是否有新版本 (仅查询, 不下载)"""
        try:
            latest, notes, url, size_mb = self._latest_release()
            def key(v):
                try: return tuple(int(x) for x in v.split("."))
                except Exception: return (0,)
            return {"ok": True, "current": APP_VERSION, "latest": latest,
                    "has_update": key(latest) > key(APP_VERSION),
                    "notes": notes[:1500], "url": url,
                    "size_mb": round(size_mb, 1)}
        except Exception as e:
            return {"ok": False, "msg": f"检查更新失败: {e}"}

    def download_update(self):
        """后台下载最新安装包到 %APPDATA%/WeatherToolkit/updates/
        进度事件: update_progress; 完成事件: update_downloaded"""
        if self.busy:
            return {"ok": False, "busy": True, "msg": "已有任务进行中"}
        try:
            latest, notes, url, size_mb = self._latest_release()
        except Exception as e:
            return {"ok": False, "msg": f"检查更新失败: {e}"}
        with self.lock:
            self.busy = True
        threading.Thread(target=self._download_job,
                         daemon=True, args=(latest, url)).start()
        return {"ok": True, "version": latest, "size_mb": round(size_mb, 1)}

    def _download_job(self, ver, url):
        tmpdir = os.path.join(_appdata_dir(), "updates")
        os.makedirs(tmpdir, exist_ok=True)
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "WeatherToolkit-Updater",
                         "Accept": "application/octet-stream"})
            resp = urllib.request.urlopen(req, timeout=30)
            total = int(resp.headers.get("Content-Length") or 0)
            path = os.path.join(tmpdir, f"WeatherToolkit-Setup-{ver}-x64.exe")
            done = 0
            last_pct = -1
            with open(path, "wb") as fh:
                while True:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if total:
                        pct = int(done * 100 / total)
                        if pct != last_pct and pct % 5 == 0:
                            self._push("update_progress", phase="download",
                                       cur=done, total=total, pct=pct)
                            last_pct = pct
            self._push("update_progress", phase="download",
                       cur=done, total=total or done, pct=100)
            self._push("update_downloaded", ok=True, path=path,
                       version=ver)
            self._push_log(f"更新包已下载: {path}")
        except Exception as e:
            self._push("update_downloaded", ok=False,
                       msg=f"下载失败: {type(e).__name__}: {e}")
        finally:
            self.busy = False

    def install_update(self, path):
        """启动安装包静默升级, 然后退出当前程序释放文件占用。
        Inno Setup /CLOSEAPPLICATIONS 会关闭本程序; 弹 UAC 属 Windows 正常行为。"""
        try:
            if not path or not os.path.isfile(path):
                return {"ok": False, "msg": "安装包不存在, 请先下载"}
            flags = ("/VERYSILENT /SUPPRESSMSGBOXES /NORESTART "
                     "/CLOSEAPPLICATIONS /FORCECLOSEAPPLICATIONS /RESTARTAPPLICATIONS")
            subprocess.Popen(f'"{path}" {flags}', shell=True)
            self._push_log("已启动更新安装, 程序即将退出")
            # 给事件推送留出时间, 再强制退出以释放 exe 占用
            threading.Thread(target=self._delayed_exit, daemon=True).start()
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "msg": f"启动安装失败: {e}"}

    @staticmethod
    def _delayed_exit():
        time.sleep(1.2)
        os._exit(0)

    # ---------------- 过境计算 (标签5) ----------------
    def transit_tle_update(self):
        """在线更新 FY-3 TLE 缓存 (CelesTrak, TLE 优先失败切 OMM)"""
        try:
            import transit_calc as tc
            data = tc.fetch_tle()
            tc.save_tle_cache(_appdata_dir(), data)
            return {"ok": True, "count": len(data["sats"]),
                    "format": data.get("format"),
                    "epoch": tc.tle_epoch(data)}
        except Exception as e:
            return {"ok": False, "msg": f"TLE 更新失败: {e}"}

    def transit_tle_status(self):
        """当前 TLE 数据来源与纪元 (前端显示数据新旧)"""
        try:
            import transit_calc as tc
            data, src = tc.load_tle(_appdata_dir())
            if not data:
                return {"ok": True, "source": "none", "count": 0,
                        "epoch": "", "format": ""}
            return {"ok": True, "source": src,
                    "count": len(data.get("sats", {})),
                    "epoch": tc.tle_epoch(data),
                    "format": data.get("format", "")}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def transit_calc(self, lat, lon, sats, hours):
        """计算成像覆盖过境 (后台线程, 事件 transit_result 推送)"""
        try:
            lat = float(lat)
            lon = float(lon)
            hours = float(hours)
        except (TypeError, ValueError):
            return {"ok": False, "msg": "经纬度/时长格式错误"}
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return {"ok": False, "msg": "经纬度超出范围"}
        if not (1 <= hours <= 24 * 14):
            return {"ok": False, "msg": "时长范围 1h ~ 14 天"}
        if not sats:
            return {"ok": False, "msg": "请至少勾选一颗卫星"}
        with self.lock:
            if self.busy:
                return {"ok": False, "busy": True, "msg": "任务进行中"}
            self.busy = True
        threading.Thread(target=self._transit_job, daemon=True,
                         args=(lat, lon, list(sats), hours)).start()
        return {"ok": True}

    def _transit_job(self, lat, lon, sats, hours):
        try:
            import transit_calc as tc
            data, src = tc.load_tle(_appdata_dir())
            if not data:
                raise ValueError("无可用 TLE 数据, 请点击「更新 TLE」联网获取")
            recs = tc.build_satrecs(data.get("sats", {}))
            recs = {k: v for k, v in recs.items() if k in sats}
            if not recs:
                raise ValueError("勾选的卫星均无有效轨道数据")
            passes = tc.passes(lat, lon, recs, hours)
            self._push("transit_result", ok=True, passes=passes,
                       source=src, epoch=tc.tle_epoch(data),
                       count=len(passes))
        except Exception as e:
            self._push("transit_result", ok=False,
                       msg=f"{type(e).__name__}: {e}", count=0)
        finally:
            self.busy = False

    # ---------------- 设置 ----------------
    def _load_settings(self):
        try:
            with open(_settings_file(), "r", encoding="utf-8") as fh:
                st = json.load(fh)
        except Exception:
            return dict(DEFAULT_SETTINGS)
        st.setdefault("out_mode", "downloads")
        st.setdefault("custom_dir", "")
        st.setdefault("geo_file", "")
        if st["out_mode"] == "pictures":     # 旧版设置归一到下载文件夹
            st["out_mode"] = "downloads"
        return st

    def get_settings(self):
        st = self._load_settings()
        st["pictures_root"] = fd.OUT_ROOT
        st["downloads_dir"] = fd.downloads_dir()
        st["base_dir"] = _base_dir()
        return {"ok": True, "settings": st}

    def save_settings(self, settings):
        st = self._load_settings()
        for k in ("out_mode", "custom_dir", "geo_file"):
            if k in settings:
                st[k] = settings[k]
        try:
            with open(_settings_file(), "w", encoding="utf-8") as fh:
                json.dump(st, fh, ensure_ascii=False, indent=1)
        except Exception as e:
            return {"ok": False, "msg": f"设置保存失败: {e}"}
        return {"ok": True}


def _write_diag(msg):
    """窗口化模式下 print 不可见, 异常信息落盘到 exe 同目录"""
    try:
        with open(os.path.join(_appdata_dir(), "fy_app_diag.log"), "a",
                  encoding="utf-8") as fh:
            import traceback
            fh.write("---- " + __import__("datetime").datetime.now().isoformat()
                     + " ----\n" + msg.rstrip() + "\n")
    except Exception:
        pass


def main():
    _migrate_legacy()
    ui = _ui_path()
    if not ui:
        _write_diag("未找到 ui/index.html (已探测: _MEIPASS=%s)"
                    % (getattr(sys, "_MEIPASS", "")))
        print("!! 未找到 ui/index.html, 前端资源缺失")
        sys.exit(1)
    try:
        api = Api()
        api._window = webview.create_window(
            "气象卫星产品解码器",
            os.path.join(ui, "index.html"),
            js_api=api, width=1500, height=940, min_size=(1160, 720))
        webview.start(http_server=True)
    except Exception:
        import traceback
        _write_diag(traceback.format_exc())
        raise


if __name__ == "__main__":
    main()
