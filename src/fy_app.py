# -*- coding: utf-8 -*-
"""WeatherToolkit GUI 主入口 — pywebview 原生窗口 + Web 前端

职责:
  - 加载 ui/index.html (EdgeWebView2 渲染)
  - js_api 桥: 文件/目录原生对话框、数据源识别、通道目录、预览渲染、
    批量出图 (一键出图)、标点管理、IP 定位、输出设置持久化
  - 后台线程渲染 + evaluate_js 进度/日志事件推送
"""
import base64
import json
import os
import sys
import threading
import urllib.request

import webview

import fy4_decode as fd
import sat_registry as sr
from fy4_cities import CITY_LIST

HDF_EXTS = (".hdf", ".HDF", ".h5", ".H5", ".he5", ".HE5")


def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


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
    return os.path.join(_base_dir(), "fy4_settings.json")

DEFAULT_SETTINGS = {"out_mode": "pictures", "custom_dir": "", "geo_file": ""}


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
        self.window = None
        self.busy = False
        self.lock = threading.Lock()

    # ---------------- 事件 ----------------
    def _push(self, type_, **kw):
        payload = {"type": type_}
        payload.update(kw)
        try:
            self.window.evaluate_js(
                f"window.App&&App.onEvent({json.dumps(payload, ensure_ascii=False)})")
        except Exception:
            pass

    def _push_log(self, text):
        self._push("log", text=text)

    def _push_progress(self, task, label, cur, total):
        self._push("progress", task=task, label=label, cur=cur, total=total)

    # ---------------- 工具 ----------------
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
        """按数据源类型准备渲染上下文 (叠加要素一次性)"""
        import fy2_svisr
        import fy3_mersi
        kind = info["kind"]
        do_cloud = bool(opts.get("cloud"))
        do_map = bool(opts.get("map"))
        markers = opts.get("markers") or None
        geo_file = (self._load_settings().get("geo_file") or "").strip()
        if kind == "FY4":
            return fd.prepare_context(path, do_cloud, do_map, markers)
        if kind == "FY2":
            return fy2_svisr.prepare_context(path, do_cloud, do_map, markers)
        if kind == "FY3":
            return fy3_mersi.prepare_context(path, do_cloud, do_map, markers,
                                             geo_file=geo_file or None)
        if kind == "GK2A":
            import gk2a_ingest
            return gk2a_ingest.prepare_context(path, do_cloud, do_map, markers)
        raise ValueError(f"不支持的数据源类型: {kind}")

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
        res = self.window.create_file_dialog(
            webview.OPEN_DIALOG, allow_multiple=False,
            file_types=("气象卫星数据文件 (*.hdf;*.HDF;*.h5;*.H5;*.he5;*.HE5;*.dat;*.DAT;*.VISSR;*.pgm;*.PGM;*.pbm;*.PBM)",
                        "所有文件 (*.*)"))
        if res:
            p = res[0] if isinstance(res, (list, tuple)) else res
            return {"ok": True, "path": p}
        return {"ok": False}

    def select_dir(self):
        res = self.window.create_file_dialog(webview.FOLDER_DIALOG)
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

    # ---------------- 设置 ----------------
    def _load_settings(self):
        try:
            with open(_settings_file(), "r", encoding="utf-8") as fh:
                st = json.load(fh)
            st.setdefault("out_mode", "pictures")
            st.setdefault("custom_dir", "")
            st.setdefault("geo_file", "")
            return st
        except Exception:
            return dict(DEFAULT_SETTINGS)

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
        with open(os.path.join(_base_dir(), "fy_app_diag.log"), "a",
                  encoding="utf-8") as fh:
            import traceback
            fh.write("---- " + __import__("datetime").datetime.now().isoformat()
                     + " ----\n" + msg.rstrip() + "\n")
    except Exception:
        pass


def main():
    ui = _ui_path()
    if not ui:
        _write_diag("未找到 ui/index.html (已探测: _MEIPASS=%s)"
                    % (getattr(sys, "_MEIPASS", "")))
        print("!! 未找到 ui/index.html, 前端资源缺失")
        sys.exit(1)
    try:
        api = Api()
        api.window = webview.create_window(
            "WeatherToolkit — 风云卫星解码工作台",
            os.path.join(ui, "index.html"),
            js_api=api, width=1500, height=940, min_size=(1160, 720))
        webview.start(http_server=True)
    except Exception:
        import traceback
        _write_diag(traceback.format_exc())
        raise


if __name__ == "__main__":
    main()
