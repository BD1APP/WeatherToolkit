# -*- coding: utf-8 -*-
"""FY-4 AGRI L1 圆盘解码器 GUI（复用同目录 fy4_decode.py 的解码函数）"""
import json
import os
import sys
import queue
import threading
import tkinter as tk
from tkinter import filedialog, ttk, messagebox, colorchooser
import fy4_decode as fd
from fy4_cities import CITY_LIST

HDF_TYPES = [("HDF 文件", "*.hdf *.HDF *.h5 *.H5 *.he5 *.HE5"), ("所有文件", "*.*")]


class QueueWriter:
    """把 print 流转发到队列，主线程刷新到日志框"""
    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(s)

    def flush(self):
        pass


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.names = []
        self.busy = False
        self.markers = fd.load_markers()      # [(name, lon, lat, (r,g,b))]
        self.mk_color = (255, 60, 60)
        root.title("FY-4 AGRI L1 圆盘解码器")
        frm = ttk.Frame(root, padding=10)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)

        r = 0
        ttk.Label(frm, text="HDF 文件:").grid(row=r, column=0, sticky="w")
        self.e_file = ttk.Entry(frm)
        self.e_file.grid(row=r, column=1, sticky="we", padx=4)
        ttk.Button(frm, text="浏览…", command=self.pick_file, width=8).grid(row=r, column=2)
        r += 1
        ttk.Label(frm, text="输出目录:").grid(row=r, column=0, sticky="w")
        self.e_out = ttk.Entry(frm)
        self.e_out.grid(row=r, column=1, sticky="we", padx=4)
        ttk.Button(frm, text="浏览…", command=self.pick_out, width=8).grid(row=r, column=2)
        r += 1
        ttk.Label(frm, text="留空 = 自动分目录: <出图根>\\\\<卫星>\\\\<日期_时次>  (出图根: 环境变量 FY4_OUT_ROOT, 默认 图片\\\\FY4)").grid(
            row=r, column=1, sticky="w")
        r += 1
        ttk.Button(frm, text="读取通道列表", command=self.load_names).grid(row=r, column=0)
        ttk.Label(frm, text="通道:").grid(row=r, column=1, sticky="e", padx=(0, 4))
        self.cb = ttk.Combobox(frm, state="readonly", width=16)
        self.cb.grid(row=r, column=1, sticky="w", padx=(40, 0))
        r += 1
        btns = ttk.Frame(frm)
        btns.grid(row=r, column=0, columnspan=3, sticky="we", pady=(6, 2))
        ttk.Button(btns, text="渲染所选通道", command=lambda: self.render([self.sel_channel()])).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="渲染全部通道", command=lambda: self.render(self.names)).pack(side="left", padx=6)
        ttk.Button(btns, text="真彩色合成", command=self.render_tc).pack(side="left", padx=6)
        r += 1
        opts = ttk.Frame(frm)
        opts.grid(row=r, column=0, columnspan=3, sticky="we")
        self.v_map = tk.BooleanVar(value=False)
        self.v_color = tk.BooleanVar(value=False)
        self.v_bar = tk.BooleanVar(value=False)
        self.v_cloud = tk.BooleanVar(value=False)
        self.v_mark = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="地理叠加(海岸线/国界/经纬网)",
                        variable=self.v_map).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(opts, text="红外伪彩温标",
                        variable=self.v_color).pack(side="left", padx=8)
        ttk.Checkbutton(opts, text="温度色标条",
                        variable=self.v_bar).pack(side="left", padx=8)
        ttk.Checkbutton(opts, text="云层检测",
                        variable=self.v_cloud).pack(side="left", padx=8)
        ttk.Checkbutton(opts, text="位置标点", variable=self.v_mark,
                        command=self.toggle_mk).pack(side="left", padx=8)
        r += 1
        # ---- 标点管理区 (勾选"位置标点"时显示) ----
        self.frm_mk = ttk.LabelFrame(frm, text="位置标点", padding=6)
        self.frm_mk.grid(row=r, column=0, columnspan=3, sticky="we", pady=4)
        rr = 0
        ttk.Label(self.frm_mk, text="城市:").grid(row=rr, column=0, sticky="w")
        self.cb_city = ttk.Combobox(self.frm_mk, state="readonly", width=32,
                                    values=[f"{n} ({a})" if a else n
                                            for n, a, lo, la in CITY_LIST])
        self.cb_city.grid(row=rr, column=1, columnspan=3, sticky="we", padx=4)
        self.cb_city.bind("<<ComboboxSelected>>", self.pick_city)
        tk.Button(self.frm_mk, text="定位本机", command=self.locate_ip,
                  width=8).grid(row=rr, column=4, padx=4)
        rr += 1
        ttk.Label(self.frm_mk, text="经度:").grid(row=rr, column=0, sticky="w")
        self.e_lon = ttk.Entry(self.frm_mk, width=10)
        self.e_lon.grid(row=rr, column=1, sticky="w", padx=4)
        ttk.Label(self.frm_mk, text="纬度:").grid(row=rr, column=1, sticky="e")
        self.e_lat = ttk.Entry(self.frm_mk, width=10)
        self.e_lat.grid(row=rr, column=1, padx=(90, 0))
        ttk.Label(self.frm_mk, text="名称:").grid(row=rr, column=2, sticky="e", padx=(6, 0))
        self.e_name = ttk.Entry(self.frm_mk, width=16)
        self.e_name.grid(row=rr, column=3, sticky="w", padx=4)
        self.btn_color = tk.Button(self.frm_mk, text="●", width=3,
                                   bg="#ff3c3c", command=self.pick_color)
        self.btn_color.grid(row=rr, column=4, padx=4)
        ttk.Button(self.frm_mk, text="添加标点", command=self.add_marker,
                   width=9).grid(row=rr, column=5, padx=4)
        rr += 1
        self.lb_mk = tk.Listbox(self.frm_mk, height=4, font=("Consolas", 9))
        self.lb_mk.grid(row=rr, column=0, columnspan=6, sticky="we")
        ttk.Button(self.frm_mk, text="删除所选", command=self.del_marker,
                   width=9).grid(row=rr, column=6, padx=(6, 0))
        self.frm_mk.grid_remove()     # 默认隐藏
        r += 1
        self.txt = tk.Text(frm, height=16, width=100, font=("Consolas", 9))
        self.txt.grid(row=r, column=0, columnspan=3, sticky="news")
        sb = ttk.Scrollbar(frm, command=self.txt.yview)
        sb.grid(row=r, column=3, sticky="ns")
        self.txt.configure(yscrollcommand=sb.set)
        frm.rowconfigure(r, weight=1)

        self.log("1. 选 HDF → 2. 读取通道列表 → 3. 选通道渲染 / 全部 / 真彩色\n"
                 "勾选项: 地理叠加(10m海岸线+国界+经纬网) / 红外伪彩温标 / 温度色标条(需伪彩) /\n"
                 "        云层检测(CH_13 BT<270K) / 位置标点(城市库794个/IP定位/自定义颜色)\n")
        self.refresh_mk()
        self.poll()

    # ---------- 标点管理 ----------
    def toggle_mk(self):
        if self.v_mark.get():
            self.frm_mk.grid()
        else:
            self.frm_mk.grid_remove()

    def pick_city(self, _=None):
        n, a, lo, la = CITY_LIST[self.cb_city.current()]
        self.e_name.delete(0, "end")
        self.e_name.insert(0, n)
        self.e_lon.delete(0, "end")
        self.e_lon.insert(0, f"{lo:.4f}")
        self.e_lat.delete(0, "end")
        self.e_lat.insert(0, f"{la:.4f}")

    def locate_ip(self):
        def job():
            try:
                import urllib.request
                req = urllib.request.Request(
                    "http://ip-api.com/json/?fields=status,city,lat,lon",
                    headers={"User-Agent": "Mozilla/5.0"})
                data = json.loads(urllib.request.urlopen(req, timeout=8).read().decode())
                if data.get("status") == "success":
                    self.root.after(0, lambda: self.fill_loc(data))
                else:
                    self.root.after(0, lambda: self.log("IP 定位失败\n"))
            except Exception as e:
                self.root.after(0, lambda e=e: self.log(f"IP 定位失败: {e}\n"))
        threading.Thread(target=job, daemon=True).start()

    def fill_loc(self, data):
        self.e_name.delete(0, "end")
        self.e_name.insert(0, data.get("city") or "本机")
        self.e_lon.delete(0, "end")
        self.e_lon.insert(0, f"{data['lon']:.4f}")
        self.e_lat.delete(0, "end")
        self.e_lat.insert(0, f"{data['lat']:.4f}")
        self.log(f"IP 定位: {data.get('city')} ({data['lon']:.3f}, {data['lat']:.3f})\n")

    def pick_color(self):
        res = colorchooser.askcolor(color="#%02x%02x%02x" % self.mk_color,
                                    title="标点颜色")
        if res and res[0]:
            self.mk_color = tuple(int(c) for c in res[0])
            self.btn_color.config(bg="#%02x%02x%02x" % self.mk_color)

    def refresh_mk(self):
        self.lb_mk.delete(0, "end")
        for n, lo, la, c in self.markers:
            self.lb_mk.insert("end", f"{n}  ({lo:.2f}, {la:.2f})")

    def add_marker(self):
        try:
            lo = float(self.e_lon.get().strip())
            la = float(self.e_lat.get().strip())
        except ValueError:
            messagebox.showwarning("提示", "经纬度格式不对")
            return
        name = self.e_name.get().strip() or "P"
        if not (-180 <= lo <= 180 and -90 <= la <= 90):
            messagebox.showwarning("提示", "经纬度范围: ±180 / ±90")
            return
        self.markers.append((name, lo, la, self.mk_color))
        fd.save_markers(self.markers)
        self.refresh_mk()
        self.log(f"已添加标点: {name} ({lo:.2f}, {la:.2f})\n")

    def del_marker(self):
        sel = self.lb_mk.curselection()
        if not sel:
            return
        n = self.markers.pop(sel[0])[0]
        fd.save_markers(self.markers)
        self.refresh_mk()
        self.log(f"已删除标点: {n}\n")

    # ---------- UI 回调 ----------
    def pick_file(self):
        p = filedialog.askopenfilename(title="选择 FY-4 AGRI L1 HDF", filetypes=HDF_TYPES)
        if p:
            self.e_file.delete(0, "end")
            self.e_file.insert(0, p)

    def pick_out(self):
        p = filedialog.askdirectory(title="选择输出目录")
        if p:
            self.e_out.delete(0, "end")
            self.e_out.insert(0, p)

    def log(self, s):
        self.txt.insert("end", s)
        self.txt.see("end")

    def poll(self):
        while True:
            try:
                self.log(self.q.get_nowait())
            except queue.Empty:
                break
        self.root.after(100, self.poll)

    def sel_channel(self):
        s = self.cb.get()
        return f"NOMChannel{s.split('_')[-1]}" if s else None

    # ---------- 校验与后台执行 ----------
    def check(self):
        path = self.e_file.get().strip()
        if not path or not os.path.isfile(path):
            messagebox.showwarning("提示", "请先选择有效的 HDF 文件")
            return None
        if self.busy:
            messagebox.showinfo("提示", "任务进行中，请稍候")
            return None
        return path

    def outdir_of(self, path):
        o = self.e_out.get().strip()
        return o or fd.default_outdir(path)

    def run_bg(self, job):
        old = sys.stdout

        def work():
            sys.stdout = QueueWriter(self.q)
            try:
                job()
            except Exception as e:
                self.q.put(f"\n!! 出错: {type(e).__name__}: {e}\n")
            finally:
                sys.stdout = old
                self.busy = False
                self.q.put("\n== 完成 ==\n")

        self.busy = True
        threading.Thread(target=work, daemon=True).start()

    # ---------- 渲染 ----------
    # ---------- 功能 ----------
    def load_names(self):
        path = self.check()
        if not path:
            return
        res = {}

        def job():
            res["names"] = fd.list_file(path) or []

        def done():
            self.names = res.get("names", [])
            if self.names:
                disp = [n.replace("NOMChannel", "CH_") for n in self.names]
                self.cb.configure(values=disp)
                self.cb.current(0)
                self.log(f"\n下拉框已更新，共 {len(self.names)} 个通道\n")
            else:
                self.log("\n未取到图像通道。\n")

        def work():
            job()
            self.root.after(0, done)

        self.run_bg(work)

    def render(self, todo):
        path = self.check()
        if not path or not todo:
            return
        todo = [n for n in todo if n]
        if not todo:
            messagebox.showwarning("提示", "请先读取通道列表")
            return
        outdir = self.outdir_of(path)
        do_map = self.v_map.get()
        do_color = self.v_color.get()
        do_bar = self.v_bar.get()
        do_cloud = self.v_cloud.get()
        markers = self.markers if self.v_mark.get() else None
        if self.v_mark.get() and not markers:
            messagebox.showwarning("提示", "已勾选位置标点但标点列表为空")
            return

        def job():
            for n in todo:
                fd.process(path, n.replace("NOMChannel", ""), outdir,
                           do_map, do_color, do_bar, do_cloud, markers)

        self.run_bg(job)

    def render_tc(self):
        path = self.check()
        if not path:
            return
        outdir = self.outdir_of(path)
        markers = self.markers if self.v_mark.get() else None

        def job():
            fd.process(path, "tc", outdir, self.v_map.get(), False,
                       False, self.v_cloud.get(), markers)

        self.run_bg(job)


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
