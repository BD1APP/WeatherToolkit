/* WeatherToolkit v3 前端 — 标签化工作台 (pywebview js_api 桥) */
"use strict";

const $ = (id) => document.getElementById(id);
const MAP_W = 2048, MAP_H = 1024;

const state = {
  tab: "viz",
  file: null, info: null, channels: [], groups: [], composites: null,
  previewSpec: null,
  selected: new Set(),
  opts: { map: false, bar: false, cloud: false, mark: false, ir_color: false },
  markers: [], cities: [],
  exporting: false, rendering: false, logCount: 0,
  /* 标签1 */
  viz: { modes: [], mode: null, file: null },
  /* 标签3 */
  frames: { assets: [], spec: null, timer: null, frames: [], idx: 0 },
  /* 标签4 */
  layers: {
    assets: [],                 // {key,sat,kind,orbit,stamp,size_mb}
    layers: new Map(),          // key -> {key,sat,stamp,spec,mode,bounds,visible,rowEl,imgEl,busy}
    catalogs: new Map(),        // path -> channel_catalog
    zTop: 10,
  },
};

/* ---------------- 基础 UI ---------------- */
function toast(msg, type = "") {
  const el = $("toast");
  el.textContent = msg;
  el.className = type;
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add("hidden"), 3200);
}
function logAppend(text) {
  const box = $("log-box");
  box.textContent += text + "\n";
  box.scrollTop = box.scrollHeight;
  state.logCount++;
  $("log-count").textContent = state.logCount > 999 ? "999+" : state.logCount;
}
function api() {
  if (!window.pywebview || !window.pywebview.api) throw new Error("后端桥未就绪");
  return window.pywebview.api;
}
async function call(fn) {
  try { return await fn(); }
  catch (e) { toast(String(e), "err"); return { ok: false }; }
}
function setStatus(text, busy) {
  const el = $("st-status");
  el.textContent = text;
  el.classList.toggle("busy", !!busy);
}
function setEP(label, cur, total) {
  $("export-progress").classList.remove("hidden");
  $("ep-label").textContent = label;
  $("ep-count").textContent = `${cur}/${total}`;
  $("ep-fill").style.width = (total ? (cur / total) * 100 : 0) + "%";
}
function hideEP() { $("export-progress").classList.add("hidden"); }

/* ---------------- 通用预览视口 (缩放/平移) ---------------- */
function makeViewer(vpId, imgId, opts = {}) {
  const vp = $(vpId), img = $(imgId);
  const v = { vp, img, zoom: 1, panx: 0, pany: 0, ready: false };
  function clampPan() {
    const w = img.naturalWidth * v.zoom, h = img.naturalHeight * v.zoom;
    if (!w || !vp.clientWidth) return;
    const mx = Math.max(0, (w - vp.clientWidth) / 2);
    const my = Math.max(0, (h - vp.clientHeight) / 2);
    v.panx = Math.min(mx, Math.max(-mx, v.panx));
    v.pany = Math.min(my, Math.max(-my, v.pany));
  }
  function apply() {
    clampPan();
    img.style.transform =
      `translate(-50%, -50%) translate(${v.panx}px, ${v.pany}px) scale(${v.zoom})`;
    if (opts.zoomEl) $(opts.zoomEl).textContent = Math.round(v.zoom * 100) + "%";
  }
  function fitScale() {
    if (!img.naturalWidth || !vp.clientWidth) return 1;
    return Math.min(vp.clientWidth / img.naturalWidth,
                    vp.clientHeight / img.naturalHeight);
  }
  function fit() {
    if (!img.naturalWidth) return;
    v.zoom = Math.min(fitScale(), 1); v.panx = 0; v.pany = 0; apply();
  }
  img.onload = () => { v.ready = true; fit(); if (opts.onLoad) opts.onLoad(); };
  vp.addEventListener("wheel", (e) => {
    e.preventDefault();
    const f = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    const nz = Math.min(12, Math.max(Math.min(fitScale(), 1), v.zoom * f));
    const r = vp.getBoundingClientRect();
    const cx = e.clientX - r.left - r.width / 2;
    const cy = e.clientY - r.top - r.height / 2;
    v.panx = cx - (cx - v.panx) * (nz / v.zoom);
    v.pany = cy - (cy - v.pany) * (nz / v.zoom);
    v.zoom = nz; apply();
  }, { passive: false });
  let drag = null;
  vp.addEventListener("mousedown", (e) => {
    drag = { x: e.clientX, y: e.clientY, px: v.panx, py: v.pany };
    vp.classList.add("dragging");
  });
  window.addEventListener("mousemove", (e) => {
    if (!drag) return;
    v.panx = drag.px + e.clientX - drag.x;
    v.pany = drag.py + e.clientY - drag.y;
    apply();
  });
  window.addEventListener("mouseup", () => {
    drag = null; vp.classList.remove("dragging");
  });
  window.addEventListener("resize", () => { if (v.ready) apply(); });
  return Object.assign(v, { apply, fit, fitScale });
}

/* 地图世界视口 (底图固定 2048×1024, 变换整个 world) */
function makeWorldViewer(vpId, worldId) {
  const vp = $(vpId), world = $(worldId);
  const w = { vp, world, zoom: 1, panx: 0, pany: 0, s0: 0.2 };
  function apply() {
    world.style.transform =
      `translate(${w.panx}px, ${w.pany}px) scale(${w.s0 * w.zoom})`;
  }
  function fitWorld() {
    if (!vp.clientWidth) return;
    w.s0 = Math.min(vp.clientWidth / MAP_W, vp.clientHeight / MAP_H);
    w.zoom = 1; w.panx = (vp.clientWidth - MAP_W * w.s0) / 2;
    w.pany = (vp.clientHeight - MAP_H * w.s0) / 2;
    apply();
  }
  function fitScale() { return Math.min(1, 0.9 / Math.max(w.s0 * w.zoom, 1e-6)); }
  function focusRect(x0, y0, x1, y1) {
    /* 世界像素矩形 → 聚焦 (transform-origin: 0 0) */
    if (!vp.clientWidth || x1 <= x0 || y1 <= y0) return fitWorld();
    let z = Math.min(vp.clientWidth / ((x1 - x0) * w.s0),
                     vp.clientHeight / ((y1 - y0) * w.s0), 24);
    z = Math.max(z, 0.2);
    const cx = (x0 + x1) / 2 * w.s0, cy = (y0 + y1) / 2 * w.s0;
    w.zoom = z;
    w.panx = vp.clientWidth / 2 - cx * z;
    w.pany = vp.clientHeight / 2 - cy * z;
    apply();
  }
  vp.addEventListener("wheel", (e) => {
    e.preventDefault();
    const f = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    const nz = Math.min(24, Math.max(0.2, w.zoom * f));
    const r = vp.getBoundingClientRect();
    const cx = e.clientX - r.left, cy = e.clientY - r.top;
    const ox = (cx - w.panx) / w.zoom, oy = (cy - w.pany) / w.zoom;
    w.panx = cx - ox * nz; w.pany = cy - oy * nz; w.zoom = nz; apply();
  }, { passive: false });
  let drag = null;
  vp.addEventListener("mousedown", (e) => {
    drag = { x: e.clientX, y: e.clientY, px: w.panx, py: w.pany };
    vp.classList.add("dragging");
  });
  window.addEventListener("mousemove", (e) => {
    if (!drag) return;
    w.panx = drag.px + e.clientX - drag.x;
    w.pany = drag.py + e.clientY - drag.y;
    apply();
  });
  window.addEventListener("mouseup", () => {
    drag = null; vp.classList.remove("dragging");
  });
  window.addEventListener("resize", fitWorld);
  return Object.assign(w, { apply, fitWorld, focusRect });
}

/* ---------------- 标签切换 ---------------- */
const viewers = {};
function switchTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".tab").forEach((t) =>
    t.classList.toggle("active", t.dataset.tab === tab));
  document.querySelectorAll(".page").forEach((p) =>
    p.classList.toggle("active", p.id === "page-" + tab));
  if (tab === "layers" && viewers.map) viewers.map.fitWorld();
  if (tab === "frames") stopFramesAnim();
}
document.querySelectorAll("#tabbar .tab").forEach((t) =>
  t.addEventListener("click", () => switchTab(t.dataset.tab)));

/* ================= 标签1 可视化数据 ================= */
function vizInit() {
  viewers.viz = makeViewer("viz-viewport", "viz-img",
                           { zoomEl: null });
  $("btn-viz-fit").addEventListener("click", () => viewers.viz.fit());
  $("btn-viz-import").addEventListener("click", () => pickAndLoad(null, true));
}
async function vizLoadCatalog(path) {
  const res = await call(() => api().mode_catalog(path));
  if (!res || !res.ok) {
    toast(res && res.msg ? res.msg : "模式目录失败", "err");
    return;
  }
  state.viz.modes = res.modes;
  state.viz.file = path;
  const box = $("viz-modes");
  box.textContent = "";
  for (const m of res.modes) {
    const b = document.createElement("button");
    b.className = "vt-btn vt-mode";
    b.dataset.mode = m.id;
    b.title = m.style;
    b.textContent = m.label;
    b.addEventListener("click", () => vizRender(m.id));
    box.appendChild(b);
  }
  if (res.modes.length) vizRender(res.modes[0].id);
}
async function vizRender(mode) {
  const path = state.viz.file;
  if (!path) return;
  document.querySelectorAll("#viz-modes .vt-mode").forEach((b) =>
    b.classList.toggle("active", b.dataset.mode === mode));
  state.viz.mode = mode;
  setStatus(`渲染 ${modeLabel(mode)}…`, true);
  $("viz-info").textContent = `渲染 ${modeLabel(mode)}…`;
  const res = await call(() => api().render_mode_preview(path, mode, {}));
  if (res && res.ok) {
    $("viz-img").src = res.image;
    $("viz-img").style.display = "block";
    $("viz-empty").classList.add("hidden");
    const m = res.meta || {};
    $("viz-info").textContent =
      `${modeLabel(mode)}${m.info ? " · " + m.info : ""} · ${state.info ? state.info.sat + " " + state.info.stamp : ""}`;
    setStatus("预览完成", false);
  } else {
    $("viz-info").textContent = "渲染失败";
    setStatus("就绪", false);
    if (res && res.msg) toast(res.msg, "err");
  }
}
function modeLabel(mode) {
  const m = state.viz.modes.find((x) => x.id === mode);
  return m ? m.label : (mode === "tc" ? "真彩色" : mode);
}

/* ================= 标签2 单帧绘制 (原 v2 工作流) ================= */
function singleInit() {
  $("btn-file").addEventListener("click", () => pickAndLoad());
  $("btn-fit").addEventListener("click", () => viewers.single.fit());
  $("btn-1to1").addEventListener("click", () => {
    const v = viewers.single;
    v.zoom = 1; v.panx = 0; v.pany = 0; v.apply();
  });
  bindOpt("opt-map", "map");
  bindOpt("opt-bar", "bar");
  bindOpt("opt-cloud", "cloud");
  bindOpt("opt-ir-color", "ir_color");
  bindOpt("opt-mark", "mark", (on) => {
    $("marker-box").classList.toggle("hidden", !on);
    if (on) ensureMarkersInit();
  });
  $("opt-tc").addEventListener("change", (e) => {
    if (e.target.checked) {
      if (state.composites && !state.composites.truecolor) {
        toast("本文件缺真彩色所需波段 (0.47/0.65/0.825)", "err");
        e.target.checked = false;
        return;
      }
      state._lastSpec = state.previewSpec;
      state.previewSpec = "tc";
      syncChannelRows();
    } else {
      state.previewSpec = state._lastSpec;
    }
    renderPreview();
  });
  $("btn-render-selected").addEventListener("click", async () => {
    if (!state.file || !state.selected.size) return;
    const specs = [...state.selected].sort((a, b) => a - b)
      .map((n) => ({ spec: n }));
    await runExport(specs);
  });
  $("btn-export-all").addEventListener("click", exportAll);
}
function bindOpt(id, key, after) {
  $(id).addEventListener("change", (e) => {
    state.opts[key] = e.target.checked;
    if (after) after(e.target.checked);
    renderPreview();
  });
}
let _mkInitDone = false;
function ensureMarkersInit() {
  if (_mkInitDone) return;
  _mkInitDone = true;
  initMarkers();
}

/* ---------------- 数据源加载 (标签1/2 共用) ---------------- */
async function pickAndLoad(p, forViz) {
  let path = p;
  if (!path) {
    const res = await call(() => api().select_file());
    if (!res || !res.ok) return;
    path = res.path;
  }
  $("file-path").value = path;
  const res = await call(() => api().load_file(path));
  if (!res || !res.ok) {
    const chip = $("sat-chip");
    chip.textContent = (res && res.msg ? res.msg : "加载失败").slice(0, 48);
    chip.dataset.kind = "ERR";
    chip.classList.remove("chip-hidden");
    if (res && res.msg) toast(res.msg, "err");
    return;
  }
  state.file = path;
  state.info = res.info;
  state.channels = res.channels;
  state.groups = res.groups;
  state.composites = res.composites;
  state.previewSpec = null;
  state.selected.clear();

  const chip = $("sat-chip");
  chip.textContent = `${res.info.sat} · ${res.info.instrument || ""} · ${res.info.stamp || ""}`;
  chip.dataset.kind = res.info.kind;
  chip.classList.remove("chip-hidden");

  $("fc-sat").textContent = res.info.sat || "—";
  $("fc-inst").textContent = res.info.instrument || "—";
  $("fc-stamp").textContent = res.info.stamp || "—";
  $("fc-size").textContent =
    `${res.info.size_mb} MB · ${res.channels.length} 通道` +
    (res.info.svisr ? ` · ${res.info.svisr.msg || ""}` : "");
  $("file-card").classList.remove("hidden");
  $("outdir").value = res.outdir || "";
  $("tc-avail").textContent = res.composites.truecolor
    ? "0.47/0.65/0.825 波段齐备" : "本文件缺真彩色波段, 自动跳过";

  renderChanGroups();
  updateButtons();
  setStatus(`已加载 ${res.info.sat} · ${res.channels.length} 通道`, false);
  toast("数据源已加载: " + res.info.sat, "ok");
  if (forViz) vizLoadCatalog(path);
}

/* ---------------- 通道分组 ---------------- */
function updateSelectedCount() {
  $("btn-render-selected").textContent = `渲染所选 (${state.selected.size})`;
  $("btn-render-selected").disabled = state.selected.size === 0 || state.exporting;
}
function syncChannelRows() {
  document.querySelectorAll(".chan-row").forEach((row) => {
    const num = Number(row.dataset.num);
    row.querySelector(".cb").checked = state.selected.has(num);
    row.classList.toggle("active", state.previewSpec === num);
  });
}
function renderChanGroups() {
  const box = $("chan-groups");
  box.textContent = "";
  for (const g of state.groups) {
    if (!g.available.length) continue;
    const grp = document.createElement("div");
    grp.className = "cgroup";
    const head = document.createElement("div");
    head.className = "cgroup-head";
    const title = document.createElement("div");
    title.className = "cgroup-title";
    title.textContent = g.title;
    if (g.partial) {
      const tag = document.createElement("span");
      tag.className = "partial-tag";
      tag.textContent = "部分波段";
      title.appendChild(tag);
    }
    const note = document.createElement("div");
    note.className = "cgroup-note";
    note.textContent = g.note;
    head.appendChild(title);
    head.appendChild(note);
    grp.appendChild(head);
    for (const num of g.available) {
      const c = state.channels.find((x) => x.num === num);
      if (!c) continue;
      const row = document.createElement("div");
      row.className = "chan-row" + (c.ir ? " ir" : "");
      row.dataset.num = num;
      row.title = c.desc || "";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "cb";
      cb.checked = state.selected.has(num);
      cb.addEventListener("click", (e) => e.stopPropagation());
      cb.addEventListener("change", () => {
        if (cb.checked) state.selected.add(num);
        else state.selected.delete(num);
        updateSelectedCount();
        syncChannelRows();
      });
      const lbl = document.createElement("span");
      lbl.className = "lbl";
      lbl.textContent = c.label;
      const wave = document.createElement("span");
      wave.className = "wave";
      wave.textContent = c.wave ? c.wave + "μm" : "—";
      const desc = document.createElement("span");
      desc.className = "desc";
      desc.textContent = c.desc || "";
      row.append(cb, lbl, wave, desc);
      row.addEventListener("click", () => {
        state.previewSpec = num;
        syncChannelRows();
        renderPreview();
      });
      grp.appendChild(row);
    }
    box.appendChild(grp);
  }
}

/* ---------------- 预览 (静默自动刷新, 无读条) ---------------- */
function buildOpts() {
  return {
    map: state.opts.map, bar: state.opts.bar, cloud: state.opts.cloud,
    mark: state.opts.mark, ir_color: state.opts.ir_color,
    markers: state.opts.mark
      ? state.markers.map((m) => [m.name, m.lon, m.lat, m.color]) : null,
  };
}
async function renderPreview() {
  if (!state.file || state.previewSpec == null) return;
  if (state.rendering) { state._rerenderPending = true; return; }
  state.rendering = true;
  const label = specLabel(state.previewSpec);
  setStatus(`渲染预览 ${label}…`, true);
  try {
    const res = await call(() =>
      api().render_preview(state.file, state.previewSpec, buildOpts()));
    if (res && res.ok) {
      $("preview-img").src = res.image;
      $("preview-img").style.display = "block";
      $("empty-state").style.display = "none";
      const m = res.meta || {};
      $("stage-label").textContent =
        `${label}${m.kind ? " [" + m.kind + "]" : ""}`;
      $("stage-meta").textContent =
        `${m.label || ""}  ${m.info || ""}  ${state.info ? state.info.sat : ""} ${state.info ? state.info.stamp : ""}`;
      setStatus("预览完成", false);
    } else if (res && res.busy) {
      state._rerenderPending = true;
    } else if (res && res.msg) {
      toast(res.msg, "err");
      logAppend("!! 预览失败: " + res.msg);
    }
  } finally {
    state.rendering = false;
    if (state._rerenderPending) {
      state._rerenderPending = false;
      renderPreview();
    }
  }
}
function specLabel(spec) {
  if (spec === "tc") return "真彩色合成";
  const c = state.channels.find((x) => x.num === Number(spec));
  return c ? c.label : String(spec);
}

/* ---------------- 标点管理 ---------------- */
function renderMkList() {
  const ul = $("mk-list");
  ul.textContent = "";
  state.markers.forEach((m, i) => {
    const li = document.createElement("li");
    const dot = document.createElement("span");
    dot.className = "mk-dot";
    dot.style.background = `rgb(${m.color[0]},${m.color[1]},${m.color[2]})`;
    const nm = document.createElement("span");
    nm.className = "mk-name";
    nm.textContent = `${m.name} (${m.lon.toFixed(2)}, ${m.lat.toFixed(2)})`;
    const del = document.createElement("button");
    del.className = "mk-del";
    del.textContent = "×";
    del.title = "删除";
    del.addEventListener("click", async () => {
      const res = await call(() => api().del_marker(i));
      if (res && res.ok) await refreshMarkers();
    });
    li.append(dot, nm, del);
    ul.appendChild(li);
  });
}
async function refreshMarkers() {
  const res = await call(() => api().get_markers());
  if (res && res.ok) {
    state.markers = res.markers;
    renderMkList();
    if (state.opts.mark && state.previewSpec != null) renderPreview();
  }
}
async function initMarkers() {
  const res = await call(() => api().get_cities());
  if (res && res.ok) {
    state.cities = res.cities;
    const sel = $("mk-city");
    for (const c of res.cities) {
      const opt = document.createElement("option");
      opt.value = `${c.name}|${c.lon}|${c.lat}`;
      opt.textContent = c.admin ? `${c.name} (${c.admin})` : c.name;
      sel.appendChild(opt);
    }
    sel.addEventListener("change", () => {
      const [n, lo, la] = sel.value.split("|");
      $("mk-name").value = n;
      $("mk-lon").value = Number(lo).toFixed(4);
      $("mk-lat").value = Number(la).toFixed(4);
    });
  }
  await refreshMarkers();
}
$("btn-locip").addEventListener("click", async () => {
  $("btn-locip").disabled = true;
  const res = await call(() => api().locate_ip());
  $("btn-locip").disabled = false;
  if (res && res.ok) {
    $("mk-name").value = res.city || "本机";
    $("mk-lon").value = res.lon.toFixed(4);
    $("mk-lat").value = res.lat.toFixed(4);
    toast(`IP 定位: ${res.city} (${res.lon.toFixed(2)}, ${res.lat.toFixed(2)})`, "ok");
  } else {
    toast(res && res.msg ? res.msg : "IP 定位失败", "err");
  }
});
$("btn-add-mk").addEventListener("click", async () => {
  const color = $("mk-color").value;
  const rgb = [parseInt(color.slice(1, 3), 16),
               parseInt(color.slice(3, 5), 16),
               parseInt(color.slice(5, 7), 16)];
  const res = await call(() =>
    api().add_marker($("mk-name").value.trim(), $("mk-lon").value.trim(),
                     $("mk-lat").value.trim(), rgb));
  if (res && res.ok) await refreshMarkers();
  else if (res && res.msg) toast(res.msg, "err");
});

/* ================= 出图 ================= */
function updateButtons() {
  const has = !!state.file;
  $("btn-export-all").disabled = !has || state.exporting;
  $("btn-export-top").disabled = !has && state.tab !== "layers";
  updateSelectedCount();
}
async function exportAll() {
  if (!state.file || state.exporting) return;
  const plan = await call(() => api().export_plan(state.file));
  if (plan && plan.ok) await runExport(plan.specs, plan.outdir);
  else if (plan && plan.msg) toast(plan.msg, "err");
}
async function runExport(specs, outdir) {
  state.exporting = true;
  updateButtons();
  setStatus(`出图中 (0/${specs.length})…`, true);
  setEP("准备出图…", 0, specs.length);
  const dir = $("outdir").value.trim() || outdir || "";
  try {
    const res = await call(() =>
      api().export_batch(state.file, specs, buildOpts(), dir));
    if (res && !res.ok && res.msg) toast(res.msg, "err");
  } finally {
    setTimeout(() => { if (state.exporting) finishExport(); }, 900000);
  }
}
function finishExport(summary) {
  state.exporting = false;
  hideEP();
  updateButtons();
  if (summary && summary.ok) {
    setStatus(`出图完成 ${summary.done}/${summary.total}`, false);
    toast(`出图完成: ${summary.done}/${summary.total} 张 → ${summary.outdir}`, "ok");
    logAppend(`== 出图完成 ${summary.done}/${summary.total} -> ${summary.outdir}`);
  } else if (summary) {
    setStatus("出图中断", false);
    toast("出图中断: " + (summary.msg || "未知错误"), "err");
  }
}

/* 顶部导出按钮: 按标签分派 */
$("btn-export-top").addEventListener("click", async () => {
  if (state.tab === "viz") {
    if (!state.viz.file || state.exporting) return;
    const m = state.viz.modes.find((x) => x.id === state.viz.mode);
    if (!m) return;
    const res = await call(() =>
      api().export_single(state.viz.file, m.spec,
                          { ir_color: false, bar: false }, m.id));
    if (res && !res.ok && res.msg) toast(res.msg, "err");
    else setEP("导出当前视图", 0, 1);
  } else if (state.tab === "single") {
    if (!state.file || state.previewSpec == null) {
      toast("请先渲染一个通道预览", "err");
      return;
    }
    const res = await call(() =>
      api().export_single(state.file, state.previewSpec, buildOpts(), null));
    if (res && !res.ok && res.msg) toast(res.msg, "err");
    else setEP("导出当前通道", 0, 1);
  } else if (state.tab === "frames") {
    $("btn-frames-gif").click();
  } else if (state.tab === "layers") {
    const L = state.layers;
    const visible = [...L.layers.values()].filter((l) => l.visible);
    if (!visible.length) { toast("请先勾选至少一个图层", "err"); return; }
    const order = visible
      .sort((a, b) => (a.stamp < b.stamp ? -1 : 1))
      .map((l) => l.key);
    const res = await call(() => api().export_layers(
      order, $("outdir").value.trim() || null,
      $("opt-coast").checked, true, $("opt-grat").checked));
    if (res && res.ok) setEP("图层合成", 0, 1);
    else if (res && res.msg) toast(res.msg, "err");
  }
});

/* ================= 标签3 多帧连续 ================= */
function framesInit() {
  $("btn-frames-import").addEventListener("click", framesImport);
  $("btn-frames-preview").addEventListener("click", framesPreview);
  $("btn-frames-gif").addEventListener("click", framesGif);
}
async function framesImport() {
  const res = await call(() => api().select_files());
  if (!res || !res.ok || !res.paths.length) return;
  const loaded = await call(() => api().load_files(res.paths));
  if (!loaded || !loaded.ok) return;
  const assets = loaded.assets;
  if (!assets.length) { toast("没有可识别的数据文件", "err"); return; }
  const sats = new Set(assets.map((a) => a.sat));
  if (sats.size > 1) toast("警告: 混入了不同卫星的数据, 已全部载入, 请自行甄别", "err");
  state.frames.assets = assets;
  state.frames.frames = [];
  stopFramesAnim();
  renderFramesList();
  await framesLoadChannels();
}
function renderFramesList() {
  const box = $("frames-list");
  box.textContent = "";
  state.frames.assets.forEach((a, i) => {
    const row = document.createElement("div");
    row.className = "asset-row";
    const no = document.createElement("span");
    no.className = "asset-no";
    no.textContent = String(i + 1).padStart(2, "0");
    const nm = document.createElement("span");
    nm.className = "asset-name";
    nm.textContent = `${a.sat} ${a.stamp}`;
    const sz = document.createElement("span");
    sz.className = "asset-sub";
    sz.textContent = `${a.size_mb}MB`;
    row.append(no, nm, sz);
    box.appendChild(row);
  });
  $("btn-frames-preview").disabled = !state.frames.assets.length;
  $("btn-frames-gif").disabled = !state.frames.assets.length;
}
async function framesLoadChannels() {
  const first = state.frames.assets[0];
  if (!first) return;
  const res = await call(() => api().load_file(first.key));
  if (!res || !res.ok) return;
  const sel = $("frame-channel");
  sel.textContent = "";
  let defaultNum = null;
  for (const c of res.channels) {
    const opt = document.createElement("option");
    opt.value = String(c.num);
    opt.textContent = `${c.label}${c.wave ? " " + c.wave + "μm" : ""}`;
    if (c.ir && defaultNum == null) defaultNum = c.num;
    sel.appendChild(opt);
  }
  if (defaultNum == null && res.channels.length) defaultNum = res.channels[0].num;
  if (defaultNum != null) sel.value = String(defaultNum);
}
function stopFramesAnim() {
  if (state.frames.timer) {
    clearInterval(state.frames.timer);
    state.frames.timer = null;
  }
}
function framesPreview() {
  if (!state.frames.frames.length) { toast("请先生成 GIF (预览使用其帧缓存)", "err"); return; }
  stopFramesAnim();
  $("frames-img").style.display = "block";
  $("frames-empty").classList.add("hidden");
  state.frames.idx = 0;
  $("frames-img").src = state.frames.frames[0];
  const delay = Math.max(50, Number($("frame-delay").value) || 300);
  state.frames.timer = setInterval(() => {
    state.frames.idx = (state.frames.idx + 1) % state.frames.frames.length;
    $("frames-img").src = state.frames.frames[state.frames.idx];
    $("frames-info").textContent =
      `帧 ${state.frames.idx + 1}/${state.frames.frames.length} · ${delay}ms`;
  }, delay);
}
function framesGif() {
  const paths = state.frames.assets.map((a) => a.key);
  if (!paths.length) return;
  const spec = Number($("frame-channel").value) || null;
  if (spec == null) { toast("请选择渲染通道", "err"); return; }
  setEP("GIF 组帧", 0, paths.length);
  setStatus("GIF 生成中…", true);
  call(() => api().build_gif(paths, spec, null,
                             Number($("frame-delay").value) || 300,
                             $("outdir").value.trim() || null));
}

/* ================= 标签4 多图层叠加 ================= */
let _layerQueue = Promise.resolve();
function layersInit() {
  viewers.map = makeWorldViewer("map-viewport", "map-world");
  $("btn-layers-import").addEventListener("click", layersImport);
  $("opt-coast").addEventListener("change", reloadCoast);
  $("opt-grat").addEventListener("change", reloadCoast);
  document.addEventListener("click", () => hideCtxMenu());
  window.addEventListener("blur", hideCtxMenu);
  initBaseMap();
}
async function initBaseMap() {
  const res = await call(() => api().map_base());
  if (res && res.ok) {
    $("map-base").src = res.image;
    viewers.map.fitWorld();
    $("map-empty").classList.add("hidden");
  }
  reloadCoast();
}
async function reloadCoast() {
  const res = await call(() =>
    api().map_coast(true, $("opt-grat").checked));
  if (res && res.ok) {
    $("map-coast").src = res.image;
    $("map-coast").style.display = $("opt-coast").checked ? "block" : "none";
  }
}
async function layersImport() {
  const res = await call(() => api().select_files());
  if (!res || !res.ok || !res.paths.length) return;
  const loaded = await call(() => api().load_files(res.paths));
  if (!loaded || !loaded.ok) return;
  for (const a of loaded.assets) {
    if (state.layers.assets.some((x) => x.key === a.key)) continue;
    state.layers.assets.push(a);
  }
  renderAssetList();
  toast(`已导入 ${loaded.assets.length} 个数据源`, "ok");
}
function layerMode() {
  return document.querySelector('input[name="layer-mode"]:checked').value;
}
function renderAssetList() {
  const box = $("asset-list");
  box.textContent = "";
  const L = state.layers;
  L.assets.forEach((a) => {
    const lyr = L.layers.get(a.key);
    const row = document.createElement("div");
    row.className = "asset-row" + (lyr && lyr.visible ? " checked" : "");
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.className = "cb";
    cb.checked = !!(lyr && lyr.visible);
    cb.addEventListener("change", () => toggleLayer(a, cb.checked, cb));
    const nm = document.createElement("div");
    nm.className = "asset-name";
    const t1 = document.createElement("span");
    t1.textContent = `${a.sat} ${a.stamp}`;
    const t2 = document.createElement("span");
    t2.className = "asset-sub";
    t2.textContent = `${a.orbit} · ${a.size_mb}MB`;
    nm.append(t1, t2);
    const badge = document.createElement("span");
    badge.className = "asset-badge";
    badge.textContent = lyr ? lyr.badgeText : "推荐";
    const orbitTag = document.createElement("span");
    orbitTag.className = "asset-orbit" + (a.orbit === "GEO" ? " geo" : "");
    orbitTag.textContent = a.orbit;
    row.append(cb, nm, orbitTag, badge);
    row.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      showCtxMenu(e, a, row);
    });
    a.rowEl = row;
    box.appendChild(row);
  });
}
async function toggleLayer(asset, on, cb) {
  const L = state.layers;
  if (on && asset.orbit === "GEO") {
    /* 静止卫星单选约束 */
    for (const other of L.assets) {
      if (other.key !== asset.key && other.orbit === "GEO") {
        const lyr = L.layers.get(other.key);
        if (lyr && lyr.visible) {
          lyr.visible = false;
          if (lyr.imgEl) lyr.imgEl.remove();
          if (other.rowEl) other.rowEl.classList.remove("checked");
          const oc = other.rowEl && other.rowEl.querySelector(".cb");
          if (oc) oc.checked = false;
        }
      }
    }
    toast("静止卫星圆盘一次仅叠加一个, 已自动切换", "");
  }
  let lyr = L.layers.get(asset.key);
  if (on) {
    if (!lyr) {
      lyr = {
        key: asset.key, sat: asset.sat, stamp: asset.stamp,
        spec: null, mode: layerMode(), visible: true, busy: false,
        badgeText: "推荐", imgEl: null, bounds: null,
      };
      L.layers.set(asset.key, lyr);
    }
    lyr.visible = true;
    asset.rowEl.classList.add("checked");
    await queueFlatten(asset, lyr);
  } else {
    if (lyr) {
      lyr.visible = false;
      if (lyr.imgEl) lyr.imgEl.remove();
    }
    asset.rowEl.classList.remove("checked");
  }
}
function queueFlatten(asset, lyr) {
  _layerQueue = _layerQueue.then(async () => {
    if (!lyr.visible) return;
    lyr.busy = true;
    setStatus(`拉平图层 ${lyr.sat} ${lyr.stamp}…`, true);
    const res = await call(() =>
      api().flatten_layer(asset.key, lyr.spec, lyr.mode, {}));
    lyr.busy = false;
    if (res && res.ok) {
      lyr.bounds = res.bounds;
      lyr.badgeText = res.meta.label || lyr.badgeText;
      const old = lyr.imgEl;
      if (old) old.remove();
      const img = document.createElement("img");
      img.className = "map-img";
      img.src = res.image;
      img.dataset.key = lyr.key;
      lyr.imgEl = img;
      $("map-layers").appendChild(img);
      positionLayer(lyr);
      restackLayers();
      renderAssetList();
      focusVisible();
      setStatus("图层就绪", false);
    } else {
      lyr.visible = false;
      if (asset.rowEl) {
        asset.rowEl.classList.remove("checked");
        const cbx = asset.rowEl.querySelector(".cb");
        if (cbx) cbx.checked = false;
      }
      setStatus("就绪", false);
      if (res && res.msg) toast("图层失败: " + res.msg, "err");
    }
  }).catch(() => {});
}
function layerPxRect(lyr) {
  const b = lyr.bounds;
  if (!b) return null;
  if (b.px0 != null) {
    return { x0: b.px0, y0: b.py0, x1: b.px1, y1: b.py1 };
  }
  const x0 = (b.lon0 + 180) / 360 * MAP_W;
  const x1 = (b.lon1 + 180) / 360 * MAP_W;
  const y0 = (90 - b.lat1) / 180 * MAP_H;
  const y1 = (90 - b.lat0) / 180 * MAP_H;
  return { x0, y0, x1, y1 };
}
function positionLayer(lyr) {
  const r = layerPxRect(lyr);
  if (!r || !lyr.imgEl) return;
  lyr.imgEl.style.left = (r.x0 / MAP_W * 100) + "%";
  lyr.imgEl.style.top = (r.y0 / MAP_H * 100) + "%";
  lyr.imgEl.style.width = ((r.x1 - r.x0) / MAP_W * 100) + "%";
  lyr.imgEl.style.height = ((r.y1 - r.y0) / MAP_H * 100) + "%";
}
function restackLayers() {
  /* 层序: 观测时间新→旧 从高到低 (zIndex 越大越靠上) */
  const L = state.layers;
  const arr = [...L.layers.values()].filter((l) => l.visible)
    .sort((a, b) => (a.stamp > b.stamp ? 1 : -1));
  arr.forEach((l, i) => { if (l.imgEl) l.imgEl.style.zIndex = i + 1; });
}
function focusVisible() {
  const L = state.layers;
  const rects = [...L.layers.values()]
    .filter((l) => l.visible && l.imgEl)
    .map(layerPxRect).filter(Boolean);
  if (!rects.length) { viewers.map.fitWorld(); return; }
  const x0 = Math.min(...rects.map((r) => r.x0));
  const y0 = Math.min(...rects.map((r) => r.y0));
  const x1 = Math.max(...rects.map((r) => r.x1));
  const y1 = Math.max(...rects.map((r) => r.y1));
  viewers.map.focusRect(x0, y0, x1, y1);
}
/* 右键通道菜单 */
async function showCtxMenu(e, asset, row) {
  const menu = $("ctx-menu");
  menu.textContent = "";
  let chans = state.layers.catalogs.get(asset.key);
  if (!chans) {
    menu.innerHTML = "<div class='ctx-item'>读取通道目录…</div>";
    menu.classList.remove("hidden");
    menu.style.left = e.clientX + "px";
    menu.style.top = e.clientY + "px";
    const res = await call(() => api().load_file(asset.key));
    menu.textContent = "";
    if (res && res.ok) {
      chans = res.channels;
      state.layers.catalogs.set(asset.key, chans);
    } else {
      menu.innerHTML = "<div class='ctx-item'>通道目录读取失败</div>";
      setTimeout(hideCtxMenu, 1500);
      return;
    }
  }
  const lyr = state.layers.layers.get(asset.key);
  const first = document.createElement("div");
  first.className = "ctx-item";
  first.textContent = "推荐模式 (默认)";
  first.addEventListener("click", () => {
    if (lyr) {
      lyr.spec = null; lyr.mode = layerMode(); lyr.badgeText = "推荐";
      queueFlatten(asset, lyr);
    }
    hideCtxMenu();
  });
  menu.appendChild(first);
  for (const c of chans) {
    const it = document.createElement("div");
    it.className = "ctx-item" + (c.ir ? " ir" : "");
    it.textContent = `${c.label} ${c.wave ? c.wave + "μm" : ""}`;
    it.addEventListener("click", () => {
      const L = state.layers;
      let l2 = L.layers.get(asset.key);
      if (!l2) {
        l2 = { key: asset.key, sat: asset.sat, stamp: asset.stamp,
               spec: c.num, mode: "gray", visible: true, busy: false,
               badgeText: c.label, imgEl: null, bounds: null };
        L.layers.set(asset.key, l2);
        if (asset.rowEl) asset.rowEl.classList.add("checked");
        if (asset.orbit === "GEO") uncheckOtherGEO(asset);
      } else {
        l2.spec = c.num;
        if (!l2.visible) { l2.visible = true; if (asset.rowEl) asset.rowEl.classList.add("checked"); }
        if (l2.mode === "ir_color" && !c.ir) l2.mode = "gray";
        l2.badgeText = c.label;
      }
      queueFlatten(asset, l2);
      renderAssetList();
      hideCtxMenu();
    });
    menu.appendChild(it);
  }
  menu.classList.remove("hidden");
  const mw = 180, mh = Math.min(menu.scrollHeight, 320);
  menu.style.left = Math.min(e.clientX, window.innerWidth - mw - 8) + "px";
  menu.style.top = Math.min(e.clientY, window.innerHeight - mh - 8) + "px";
}
function uncheckOtherGEO(asset) {
  const L = state.layers;
  for (const other of L.assets) {
    if (other.key !== asset.key && other.orbit === "GEO") {
      const lyr = L.layers.get(other.key);
      if (lyr && lyr.visible) {
        lyr.visible = false;
        if (lyr.imgEl) lyr.imgEl.remove();
        if (other.rowEl) {
          other.rowEl.classList.remove("checked");
          const oc = other.rowEl.querySelector(".cb");
          if (oc) oc.checked = false;
        }
      }
    }
  }
}
function hideCtxMenu() {
  $("ctx-menu").classList.add("hidden");
}

/* ---------------- 设置模态 ---------------- */
async function loadSettings() {
  const res = await call(() => api().get_settings());
  if (!res || !res.ok) return;
  const st = res.settings;
  $("out-mode").value = st.out_mode;
  $("custom-dir").value = st.custom_dir || "";
  $("geo-file").value = st.geo_file || "";
  $("custom-dir-row").classList.toggle("hidden", st.out_mode !== "custom");
}
async function saveSettings() {
  await call(() => api().save_settings({
    out_mode: $("out-mode").value,
    custom_dir: $("custom-dir").value,
    geo_file: $("geo-file").value,
  }));
  if (state.file) pickAndLoad(state.file);
}
$("out-mode").addEventListener("change", () => {
  $("custom-dir-row").classList.toggle("hidden",
                                       $("out-mode").value !== "custom");
  saveSettings();
});
$("btn-custom-dir").addEventListener("click", async () => {
  const res = await call(() => api().select_dir());
  if (res && res.ok) { $("custom-dir").value = res.path; saveSettings(); }
});
$("btn-geo-file").addEventListener("click", async () => {
  const res = await call(() => api().select_file());
  if (res && res.ok) { $("geo-file").value = res.path; saveSettings(); }
});
$("btn-settings").addEventListener("click", () =>
  $("settings-modal").classList.remove("hidden"));
document.querySelectorAll("[data-close-modal]").forEach((el) =>
  el.addEventListener("click", () => $("settings-modal").classList.add("hidden")));

/* ---------------- 日志抽屉 ---------------- */
$("btn-log").addEventListener("click", () => {
  const d = $("log-drawer");
  d.classList.toggle("collapsed");
  if (!d.classList.contains("collapsed")) {
    $("log-count").textContent = 0;
    state.logCount = 0;
  }
});
$("btn-log-clear").addEventListener("click", () => { $("log-box").textContent = ""; });

/* ---------------- 后端事件 ---------------- */
window.App = {
  onEvent(p) {
    switch (p.type) {
      case "log":
        logAppend(p.text);
        break;
      case "progress":
        if (state.exporting || p.task === "gif" || p.task === "export") {
          setEP(p.label || "出图", p.cur, p.total);
        }
        break;
      case "export_done":
        finishExport(p);
        break;
      case "gif_frame":
        state.frames.frames[p.index] = p.image;
        if (state.tab === "frames" && p.index === 0) {
          stopFramesAnim();
          $("frames-img").src = p.image;
          $("frames-img").style.display = "block";
          $("frames-empty").classList.add("hidden");
        }
        break;
      case "gif_done":
        hideEP();
        setStatus("就绪", false);
        if (p.ok) {
          toast(`GIF 已生成 (${p.frames} 帧)`, "ok");
          $("frames-info").textContent = `GIF 完成: ${p.path.split("\\").pop()}`;
        } else {
          toast("GIF 失败: " + (p.msg || "未知错误"), "err");
        }
        break;
    }
  },
};

/* ---------------- 初始化 ---------------- */
function waitApi(attempt = 0) {
  if (window.pywebview && window.pywebview.api) {
    loadSettings();
    return;
  }
  if (attempt < 100) setTimeout(() => waitApi(attempt + 1), 100);
  else toast("后端桥初始化失败", "err");
}
window.addEventListener("DOMContentLoaded", () => {
  viewers.single = makeViewer("viewport", "preview-img", {});
  vizInit();
  framesInit();
  layersInit();
  updateButtons();
  waitApi();
});
