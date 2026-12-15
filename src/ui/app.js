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
  viz: { modes: [], mode: null, file: null, map: true },
  /* 标签3 */
  frames: { assets: [], spec: null, timer: null, frames: [], idx: 0,
            playing: false, rendering: false },
  /* 标签4 */
  layers: {
    assets: [],                 // {key,sat,kind,orbit,stamp,size_mb}
    layers: new Map(),          // key -> {key,sat,stamp,spec,mode,bounds,visible,rowEl,imgEl,busy}
    catalogs: new Map(),        // path -> channel_catalog
    zTop: 10,
  },
};

/* ---------------- 基础 UI ---------------- */
const ICON_X = '<svg class="ic"><use href="#i-x"/></svg>';
const ICON_PAUSE = '<svg class="ic"><use href="#i-pause"/></svg>';
const ICON_PLAY = '<svg class="ic"><use href="#i-play"/></svg>';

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
/* 全局错误上报: 任何 JS 异常立即 toast + 日志, 避免"点了没反应"无从排查 */
window.addEventListener("error", (e) => {
  try {
    const msg = `JS错误: ${e.message} (${(e.filename || "").split("/").pop()}:${e.lineno})`;
    toast(msg, "err");
    logAppend("!! " + msg);
  } catch (_) { /* 忽略 */ }
});
window.addEventListener("unhandledrejection", (e) => {
  try {
    const msg = "异步错误: " + (e.reason && e.reason.message ? e.reason.message : e.reason);
    toast(msg, "err");
    logAppend("!! " + msg);
  } catch (_) { /* 忽略 */ }
});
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

/* ================= 3D 地球 (Three.js, 图层合成到离屏 UV 画布) ================= */
const G = {
  ready: false, THREE: null,
  renderer: null, scene: null, camera: null, controls: null,
  tex: null, canvas: null, ctx: null,
  baseImg: null, coastImg: null, baseRetry: 0,
};
const DEFAULT_CAM = { x: 0, y: 0.4, z: 3 };

async function initGlobe() {
  if (G.ready) return;
  try {
    const THREE = await import("three");
    const { OrbitControls } =
      await import("three/addons/controls/OrbitControls.js");
    G.THREE = THREE;
    const vp = $("globe-viewport");
    G.renderer = new THREE.WebGLRenderer({ antialias: true });
    G.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    vp.appendChild(G.renderer.domElement);
    G.scene = new THREE.Scene();
    G.camera = new THREE.PerspectiveCamera(45, 1, 0.01, 100);
    G.camera.position.set(DEFAULT_CAM.x, DEFAULT_CAM.y, DEFAULT_CAM.z);
    G.controls = new OrbitControls(G.camera, G.renderer.domElement);
    G.controls.enableDamping = true;
    G.controls.dampingFactor = 0.08;
    G.controls.enablePan = false;
    G.controls.minDistance = 1.15;      // 贴地
    G.controls.maxDistance = 6;         // 远观
    G.controls.rotateSpeed = 0.55;
    /* 按需渲染: 仅交互/纹理变化时提交帧 (持续 60fps 会拖垮窗口拖拽) */
    G.dirty = true;
    G.controls.addEventListener("change", () => { G.dirty = true; });
    G.controls.update();
    /* 离屏合成画布: equirectangular 坐标系 = SphereGeometry 原生 UV */
    G.canvas = document.createElement("canvas");
    G.canvas.width = MAP_W;
    G.canvas.height = MAP_H;
    G.ctx = G.canvas.getContext("2d");
    G.tex = new THREE.CanvasTexture(G.canvas);
    G.tex.colorSpace = THREE.SRGBColorSpace;
    G.globe = new THREE.Mesh(
      new THREE.SphereGeometry(1, 128, 64),
      new THREE.MeshBasicMaterial({ map: G.tex }));
    G.scene.add(G.globe);
    /* 大气边缘 (背面球壳微光) */
    G.scene.add(new THREE.Mesh(
      new THREE.SphereGeometry(1.02, 64, 32),
      new THREE.MeshBasicMaterial({ color: 0x2a4a5a, side: THREE.BackSide,
                                    transparent: true, opacity: .3 })));
    resizeGlobe();
    G.ready = true;
    redrawGlobe();
    $("map-empty").classList.add("hidden");
    animateGlobe();
  } catch (e) {
    toast("3D 地球初始化失败: " + e.message, "err");
    logAppend("!! globe: " + e.message);
  }
}
function resizeGlobe() {
  if (!G.renderer) return;
  const vp = $("globe-viewport");
  const w = vp.clientWidth, h = vp.clientHeight;
  if (!w || !h) return;
  G.renderer.setSize(w, h, false);
  G.camera.aspect = w / h;
  G.camera.updateProjectionMatrix();
  G.dirty = true;
}
let _resizeTimer = null;
window.addEventListener("resize", () => {
  if (!G.ready) return;
  clearTimeout(_resizeTimer);
  _resizeTimer = setTimeout(resizeGlobe, 150);
});
function animateGlobe() {
  requestAnimationFrame(animateGlobe);
  if (!G.ready) return;
  const moving = G.controls.update();   // damping 惯性期间返回 true
  if (!moving && !G.dirty) return;      // 无变化不提交 GPU 帧
  G.dirty = false;
  G.renderer.render(G.scene, G.camera);
}
/* 经纬 → 球面方向 (对齐 SphereGeometry UV: u=(lon+180)/360, v=(90-lat)/180) */
function latLonToVec3(lat, lon, r) {
  const t = (90 - lat) * Math.PI / 180, p = (lon + 180) * Math.PI / 180;
  return new (G.THREE.Vector3)(
    -Math.cos(p) * Math.sin(t) * r,
    Math.cos(t) * r,
    Math.sin(p) * Math.sin(t) * r);
}
function resetGlobeView() {
  if (!G.ready) return;
  G.camera.position.set(DEFAULT_CAM.x, DEFAULT_CAM.y, DEFAULT_CAM.z);
  G.controls.target.set(0, 0, 0);
  G.controls.update();
  G.dirty = true;
}
function focusGlobeAt(lat, lon) {
  if (!G.ready) return;
  const d = G.camera.position.length();
  const dir = latLonToVec3(lat, lon, 1);
  G.camera.position.copy(dir.multiplyScalar(d));
  G.controls.target.set(0, 0, 0);
  G.controls.update();
}
/* 重绘离屏合成画布: 深海底色 → 底图 → 图层(旧→新) → 海岸线/经纬网 */
function redrawGlobe() {
  if (!G.ctx) return;
  const c = G.ctx;
  c.fillStyle = "#0a1520";
  c.fillRect(0, 0, MAP_W, MAP_H);
  if (G.baseImg) c.drawImage(G.baseImg, 0, 0, MAP_W, MAP_H);
  const L = state.layers;
  [...L.layers.values()]
    .filter((l) => l.visible && (l.imgs || []).length)
    .sort((a, b) => (a.stamp > b.stamp ? 1 : -1))
    .forEach((l) => (l.imgs || []).forEach((s) => {
      const r = layerPxRect(s.bounds);
      if (r) c.drawImage(s.img, r.x0, r.y0, r.x1 - r.x0, r.y1 - r.y0);
    }));
  if (G.coastImg && $("opt-coast").checked)
    c.drawImage(G.coastImg, 0, 0, MAP_W, MAP_H);
  if (G.cities && $("opt-city").checked) {
    c.fillStyle = "#6fbdd0";
    for (const ct of G.cities) {
      const x = (ct.lon + 180) / 360 * MAP_W;
      const y = (90 - ct.lat) / 180 * MAP_H;
      c.beginPath(); c.arc(x, y, 2, 0, 6.2832); c.fill();
    }
  }
  if (G.tex) { G.tex.needsUpdate = true; G.dirty = true; }
}

/* ---------------- 标签切换 ---------------- */
const viewers = {};
function switchTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".tab").forEach((t) =>
    t.classList.toggle("active", t.dataset.tab === tab));
  document.querySelectorAll(".page").forEach((p) =>
    p.classList.toggle("active", p.id === "page-" + tab));
  if (tab === "layers") resizeGlobe();
  if (tab === "frames") stopFramesAnim();
}
document.querySelectorAll("#tabbar .tab").forEach((t) =>
  t.addEventListener("click", () => switchTab(t.dataset.tab)));

/* ================= 标签1 可视化数据 ================= */
function vizInit() {
  viewers.viz = makeViewer("viz-viewport", "viz-img", { zoomEl: null });
  $("btn-viz-fit").addEventListener("click", () => viewers.viz.fit());
  $("btn-viz-map").addEventListener("click", () => {
    state.viz.map = !state.viz.map;
    $("btn-viz-map").classList.toggle("active", state.viz.map);
    if (state.viz.file) vizRender(state.viz.mode);
  });
  $("btn-viz-city").addEventListener("click", () => {
    state.viz.city = !state.viz.city;
    $("btn-viz-city").classList.toggle("active", state.viz.city);
    if (state.viz.file) vizRender(state.viz.mode);
  });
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
  const res = await call(() => api().render_mode_preview(
    path, mode, { map: state.viz.map !== false,
                  city: state.viz.city === true }));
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
  $("btn-export-side").addEventListener("click", exportCurrentPreview);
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
    del.innerHTML = ICON_X;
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
  $("btn-export-side").disabled = !has || state.previewSpec == null;
  $("btn-export-top").disabled = false;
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
    showExportDone(summary);
  } else if (summary) {
    setStatus("出图中断", false);
    toast("出图中断: " + (summary.msg || "未知错误"), "err");
  }
}
function showExportDone(summary) {
  $("export-ok-msg").textContent =
    `已导出 ${summary.done}/${summary.total} 张产品图`;
  $("export-ok-dir").textContent = summary.outdir || "";
  $("export-modal").classList.remove("hidden");
}
document.querySelectorAll("[data-close-export]").forEach((el) =>
  el.addEventListener("click", () =>
    $("export-modal").classList.add("hidden")));

/* 顶部导出按钮: 按标签分派 */
$("btn-export-top").addEventListener("click", () => {
  if (state.tab === "viz") {
    if (!state.viz.file || state.exporting) return;
    const m = state.viz.modes.find((x) => x.id === state.viz.mode);
    if (!m) return;
    call(() => api().export_single(state.viz.file, m.spec,
                                   { ir_color: false, bar: false }, null))
      .then((res) => {
        if (res && !res.ok && res.msg) toast(res.msg, "err");
        else setEP("导出当前视图", 0, 1);
      });
  } else if (state.tab === "single") {
    exportCurrentPreview();
  } else if (state.tab === "frames") {
    framesGif();
  } else if (state.tab === "layers") {
    exportLayers();
  }
});
function exportCurrentPreview() {
  if (!state.file || state.previewSpec == null) {
    toast("请先渲染一个通道预览", "err");
    return;
  }
  call(() => api().export_single(state.file, state.previewSpec,
                                 buildOpts(), null)).then((res) => {
    if (res && !res.ok && res.msg) toast(res.msg, "err");
    else setEP("导出当前通道", 0, 1);
  });
}

/* ================= 标签3 多帧连续 ================= */
function framesInit() {
  $("btn-frames-import").addEventListener("click", framesImport);
  $("btn-frames-import-dir").addEventListener("click", framesImportDir);
  $("btn-frames-preview").addEventListener("click", framesPreview);
  $("btn-frames-gif").addEventListener("click", framesGif);
  $("btn-frames-pause").addEventListener("click", framesTogglePause);
}
async function framesImportDir() {
  /* 选文件夹 → 后端递归枚举全部文件自动识别; 多次导入可累积不同文件夹 */
  const res = await call(() => api().select_dir());
  if (!res || !res.ok || !res.path) return;
  setStatus("扫描文件夹…", true);
  const loaded = await call(() => api().load_files([res.path]));
  setStatus("就绪", false);
  if (!loaded || !loaded.ok) return;
  const assets = loaded.assets;
  if (!assets.length) {
    toast("文件夹内没有可识别的数据文件", "err");
    return;
  }
  const allSats = new Set(
    [...state.frames.assets, ...assets].map((a) => a.sat));
  if (allSats.size > 1) {
    toast("警告: 载入列表混入了不同卫星的数据, 请自行甄别", "err");
  }
  let added = 0;
  for (const a of assets) {
    if (state.frames.assets.some((x) => x.key === a.key)) continue;
    state.frames.assets.push(a);
    added++;
  }
  state.frames.frames = [];
  stopFramesAnim();
  $("btn-frames-pause").classList.add("hidden");
  renderFramesList();
  await framesLoadChannels();
  toast(`文件夹导入: 新增 ${added} 个` +
        (added < assets.length ? ` (跳过 ${assets.length - added} 个已存在)` : ""),
        "ok");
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
  $("btn-frames-pause").classList.add("hidden");
  renderFramesList();
  await framesLoadChannels();
  /* 导入后立即渲染帧并自动播放 */
  framesPreview();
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
    const t1 = document.createElement("span");
    t1.textContent = `${a.sat} ${a.stamp}`;
    const t2 = document.createElement("span");
    t2.className = "asset-sub";
    t2.textContent = `${a.size_mb}MB`;
    nm.append(t1, t2);
    const del = document.createElement("button");
    del.className = "asset-del";
    del.innerHTML = ICON_X;
    del.title = "移除该文件";
    del.addEventListener("click", () => {
      state.frames.assets.splice(i, 1);
      state.frames.frames = [];
      stopFramesAnim();
      $("btn-frames-pause").classList.add("hidden");
      $("frames-img").style.display = "none";
      $("frames-empty").classList.remove("hidden");
      $("frames-info").textContent = "就绪";
      renderFramesList();
      framesLoadChannels();
    });
    row.append(no, nm, del);
    box.appendChild(row);
  });
  $("btn-frames-preview").disabled = !state.frames.assets.length;
  $("btn-frames-gif").disabled = !state.frames.assets.length;
}
async function framesLoadChannels() {
  const first = state.frames.assets[0];
  if (!first) { $("frame-channel").textContent = ""; return; }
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
/* 渲染帧 → 逐帧到达后自动播放 */
function framesPreview() {
  const paths = state.frames.assets.map((a) => a.key);
  if (!paths.length || state.frames.rendering) return;
  stopFramesAnim();
  state.frames.frames = [];
  state.frames.rendering = true;
  $("btn-frames-preview").textContent = "渲染帧中…";
  $("btn-frames-preview").disabled = true;
  $("frames-info").textContent = "帧渲染中…";
  call(() => api().render_frames(paths, Number($("frame-channel").value),
                                 null, Number($("frame-delay").value) || 300,
                                 framesOpts()));
}
function framesOpts() {
  return { map: $("opt-frames-map").checked,
           city: $("opt-frames-city").checked };
}
function framesStartPlay() {
  const F = state.frames;
  if (!F.frames.length) return;
  $("frames-img").style.display = "block";
  $("frames-empty").classList.add("hidden");
  $("btn-frames-pause").classList.remove("hidden");
  $("btn-frames-pause").innerHTML = ICON_PAUSE;
  F.playing = true;
  if (F.timer) clearInterval(F.timer);
  F.timer = setInterval(() => {
    F.idx = (F.idx + 1) % F.frames.length;
    $("frames-img").src = F.frames[F.idx];
    $("frames-info").textContent =
      `帧 ${F.idx + 1}/${F.frames.length} · ${Math.max(50, Number($("frame-delay").value) || 300)}ms`;
  }, Math.max(50, Number($("frame-delay").value) || 300));
}
function stopFramesAnim() {
  if (state.frames.timer) {
    clearInterval(state.frames.timer);
    state.frames.timer = null;
  }
  state.frames.playing = false;
}
function framesTogglePause() {
  const F = state.frames;
  if (!F.frames.length) return;
  if (F.playing) {
    stopFramesAnim();
    $("btn-frames-pause").innerHTML = ICON_PLAY;
    $("frames-info").textContent = `已暂停 (帧 ${F.idx + 1}/${F.frames.length})`;
  } else {
    framesStartPlay();
  }
}
async function framesGif() {
  const paths = state.frames.assets.map((a) => a.key);
  if (!paths.length || state.frames.rendering) {
    if (state.frames.rendering) toast("帧渲染中, 请稍候", "err");
    return;
  }
  const spec = Number($("frame-channel").value) || null;
  if (spec == null) { toast("请选择渲染通道", "err"); return; }
  const first = state.frames.assets[0];
  const last = state.frames.assets[state.frames.assets.length - 1];
  const defName = `${(first.sat || "frames").replace(/[^\\w-]/g, "")}_${first.stamp}_${last.stamp}.gif`;
  const sv = await call(() => api().select_save_file(defName));
  if (!sv || !sv.ok) return;                       // 用户取消
  setEP("GIF 组帧", 0, paths.length);
  setStatus("GIF 生成中…", true);
  call(() => api().build_gif(paths, spec, null,
                             Number($("frame-delay").value) || 300,
                             sv.path, framesOpts()));
}

/* ================= 标签4 多图层叠加 ================= */
let _layerQueue = Promise.resolve();
function layersInit() {
  $("btn-layers-import").addEventListener("click", layersImport);
  $("btn-layers-export").addEventListener("click", exportLayers);
  $("btn-globe-reset").addEventListener("click", resetGlobeView);
  $("opt-coast").addEventListener("change", redrawGlobe);
  $("opt-grat").addEventListener("change", reloadCoast);
  $("opt-city").addEventListener("change", redrawGlobe);
  call(() => api().get_cities()).then((res) => {   // 城市库缓存 (3D 点标注)
    if (res && res.ok) { G.cities = res.cities; redrawGlobe(); }
  });
  $("layers-all").addEventListener("change", (e) => {
    const on = e.target.checked;
    for (const a of state.layers.assets) {
      const cbx = a.rowEl && a.rowEl.querySelector(".cb");
      if (cbx) cbx.checked = on;
      toggleLayer(a, on);
    }
    if (on) toast("已按图层约束全选 (静止卫星仅保留一个)", "");
  });
  document.addEventListener("click", () => hideCtxMenu());
  window.addEventListener("blur", hideCtxMenu);
}
async function exportLayers() {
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
async function initBaseMap() {
  const res = await call(() => api().map_base());
  if (res && res.ok) {
    const img = new Image();
    img.onload = () => { G.baseImg = img; redrawGlobe(); };
    img.src = res.image;
    G.baseRetry = 0;
    $("map-empty").classList.add("hidden");
  } else {
    if (res && res.msg) toast("底图加载失败: " + res.msg, "err");
    if (++G.baseRetry <= 2) setTimeout(initBaseMap, 2000);   // 自动重试
  }
  reloadCoast();
}
async function reloadCoast() {
  const res = await call(() =>
    api().map_coast(true, $("opt-grat").checked));
  if (res && res.ok) {
    const img = new Image();
    img.onload = () => { G.coastImg = img; redrawGlobe(); };
    img.src = res.image;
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
  $("layers-all").checked = false;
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
    const del = document.createElement("button");
    del.className = "asset-del";
    del.innerHTML = ICON_X;
    del.title = "移除该素材";
    del.addEventListener("click", () => deleteAsset(a));
    row.append(cb, nm, orbitTag, badge, del);
    row.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      showCtxMenu(e, a, row);
    });
    a.rowEl = row;
    box.appendChild(row);
  });
}
function deleteAsset(asset) {
  const L = state.layers;
  const lyr = L.layers.get(asset.key);
  if (lyr) removeLayerImgs(lyr);
  L.layers.delete(asset.key);
  L.assets = L.assets.filter((x) => x.key !== asset.key);
  renderAssetList();
  focusVisible();
  toast("素材已移除", "");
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
          removeLayerImgs(lyr);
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
        badgeText: "推荐", imgs: [], segs: [],
      };
      L.layers.set(asset.key, lyr);
    }
    lyr.visible = true;
    asset.rowEl.classList.add("checked");
    await queueFlatten(asset, lyr);
  } else {
    if (lyr) {
      lyr.visible = false;
      removeLayerImgs(lyr);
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
      removeLayerImgs(lyr);
      lyr.segs = res.segments || [];
      lyr.badgeText = res.meta.label || lyr.badgeText;
      $("map-empty").classList.add("hidden");
      for (const seg of lyr.segs) {
        const img = new Image();
        img.onload = () => redrawGlobe();
        img.src = seg.image;
        lyr.imgs.push({ img, bounds: seg.bounds });
      }
      redrawGlobe();
      renderAssetList();
      focusVisible();
      setStatus("图层就绪", false);
    } else {
      lyr.visible = false;
      removeLayerImgs(lyr);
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
function layerPxRect(bounds) {
  const b = bounds;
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
function removeLayerImgs(lyr) {
  lyr.imgs = [];
  redrawGlobe();
}
function focusVisible() {
  const L = state.layers;
  const rects = [];
  for (const l of L.layers.values()) {
    if (!l.visible) continue;
    for (const seg of (l.segs || [])) {
      const r = layerPxRect(seg.bounds);
      if (r) rects.push(r);
    }
  }
  if (!rects.length) { resetGlobeView(); return; }
  const x0 = Math.min(...rects.map((r) => r.x0));
  const y0 = Math.min(...rects.map((r) => r.y0));
  const x1 = Math.max(...rects.map((r) => r.x1));
  const y1 = Math.max(...rects.map((r) => r.y1));
  /* 世界像素矩形中心 → 经纬 → 相机对准 */
  focusGlobeAt(90 - ((y0 + y1) / 2 / MAP_H * 180),
               ((x0 + x1) / 2 / MAP_W * 360) - 180);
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
               badgeText: c.label, imgs: [], segs: [] };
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
        removeLayerImgs(lyr);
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

/* ---------------- 程序更新 ---------------- */
let updateInfo = null;   // 最近一次 check_update 结果
async function loadVersion() {
  const res = await call(() => api().get_version());
  if (res && res.ok) {
    $("st-right").textContent = `气象卫星产品解码器 v${res.version}`;
    $("update-ver").textContent = `v${res.version}`;
  }
}
$("btn-check-update").addEventListener("click", async () => {
  const btn = $("btn-check-update");
  btn.disabled = true;
  $("update-status").textContent = "检查中…";
  $("update-status").style.color = "";
  const res = await call(() => api().check_update());
  btn.disabled = false;
  if (!res || !res.ok) {
    $("update-status").textContent = res && res.msg ? res.msg : "检查失败";
    $("update-status").style.color = "var(--err)";
    return;
  }
  updateInfo = res;
  if (res.has_update) {
    $("update-status").textContent = `发现新版本 v${res.latest}（约 ${res.size_mb} MB）`;
    $("update-status").style.color = "var(--accent)";
    $("btn-download-update").classList.remove("hidden");
    $("update-notes").textContent = res.notes || "";
    $("update-notes").classList.remove("hidden");
  } else {
    $("update-status").textContent = "已是最新版本";
    $("update-status").style.color = "var(--ok)";
    $("btn-download-update").classList.add("hidden");
  }
});
$("btn-download-update").addEventListener("click", async () => {
  if (!updateInfo || !updateInfo.url) return;
  const btn = $("btn-download-update");
  btn.disabled = true;
  btn.textContent = "下载中…";
  $("update-status").textContent = "正在下载安装包…";
  $("update-status").style.color = "var(--accent)";
  $("update-bar-wrap").classList.remove("hidden");
  $("update-bar-fill").style.width = "0%";
  $("update-pct").textContent = "0%";
  const res = await call(() => api().download_update());
  if (!res || !res.ok) {
    btn.disabled = false;
    btn.textContent = "下载并安装";
    $("update-status").textContent = res && res.msg ? res.msg : "下载启动失败";
    $("update-status").style.color = "var(--err)";
  }
});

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

/* ================= 标签5 过境计算 ================= */
function transitInit() {
  $("btn-tr-locate").addEventListener("click", async () => {
    const res = await call(() => api().locate_ip());
    if (res && res.ok) {
      $("tr-lat").value = res.lat.toFixed(3);
      $("tr-lon").value = res.lon.toFixed(3);
      toast(`定位: ${res.city || "本机"} (${res.lat.toFixed(2)}, ${res.lon.toFixed(2)})`, "ok");
    } else if (res && res.msg) {
      toast(res.msg, "err");
    }
  });
  $("btn-tr-calc").addEventListener("click", transitCalc);
  $("btn-tr-tle").addEventListener("click", transitTleUpdate);
  transitFillCities();
  transitTleStatus();
}
async function transitFillCities() {
  const res = await call(() => api().get_cities());
  if (!res || !res.ok) return;
  const sel = $("tr-city");
  sel.innerHTML = "";
  const opt0 = document.createElement("option");
  opt0.value = "";
  opt0.textContent = "手动输入经纬度";
  sel.appendChild(opt0);
  for (const c of res.cities) {
    const o = document.createElement("option");
    o.value = `${c.lat},${c.lon}`;
    o.textContent = `${c.name}`;
    sel.appendChild(o);
  }
  sel.addEventListener("change", () => {
    if (!sel.value) return;
    const [la, lo] = sel.value.split(",").map(Number);
    $("tr-lat").value = la.toFixed(3);
    $("tr-lon").value = lo.toFixed(3);
  });
}
async function transitTleStatus() {
  const res = await call(() => api().transit_tle_status());
  const el = $("tr-tle-status");
  if (!res || !res.ok || res.source === "none") {
    el.textContent = "TLE: 无数据 — 请点击「更新 TLE」";
    return;
  }
  const srcName = { cache: "缓存", builtin: "内置兜底" }[res.source] || res.source;
  el.textContent =
    `TLE: ${srcName} · ${res.count} 颗 · 纪元 ${res.epoch || "?"} · ${res.format}`;
}
async function transitTleUpdate() {
  const btn = $("btn-tr-tle");
  btn.disabled = true;
  setStatus("更新 TLE…", true);
  const res = await call(() => api().transit_tle_update());
  btn.disabled = false;
  setStatus("就绪", false);
  if (res && res.ok) {
    toast(`TLE 已更新: ${res.count} 颗 · 纪元 ${res.epoch}`, "ok");
  } else if (res && res.msg) {
    toast(res.msg, "err");
  }
  transitTleStatus();
}
async function transitCalc() {
  const lat = parseFloat($("tr-lat").value);
  const lon = parseFloat($("tr-lon").value);
  if (Number.isNaN(lat) || Number.isNaN(lon)) {
    toast("请先选择城市或输入经纬度", "err");
    return;
  }
  const sats = [...document.querySelectorAll(".tr-sat-cb:checked")]
    .map((c) => c.value);
  if (!sats.length) { toast("请至少勾选一颗卫星", "err"); return; }
  const hours = Number($("tr-hours").value) || 48;
  const btn = $("btn-tr-calc");
  btn.disabled = true;
  setStatus(`计算过境 ${lat.toFixed(2)}, ${lon.toFixed(2)} …`, true);
  const res = await call(() =>
    api().transit_calc(lat, lon, sats, hours));
  if (res && res.ok) return;                 // 结果经事件 transit_result 到达
  btn.disabled = false;
  setStatus("就绪", false);
  if (res && res.msg) toast(res.msg, "err");
}
function _trLocal(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const p = (n, w = 2) => String(n).padStart(w, "0");
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ` +
         `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
function _trDur(s) {
  const m = Math.floor(s / 60), r = s % 60;
  return m ? `${m}分${r}秒` : `${r}秒`;
}
function transitRender(p) {
  const btn = $("btn-tr-calc");
  btn.disabled = false;
  setStatus("就绪", false);
  if (!p.ok) { toast(p.msg || "过境计算失败", "err"); return; }
  const body = $("tr-body");
  body.innerHTML = "";
  for (const a of p.passes) {
    const tr = document.createElement("tr");
    [a.sat, _trLocal(a.start), _trLocal(a.end), _trDur(a.dur_s),
     `${a.min_dist_km} km`].forEach((v) => {
      const td = document.createElement("td");
      td.textContent = v;
      tr.appendChild(td);
    });
    body.appendChild(tr);
  }
  $("tr-table").classList.toggle("hidden", !p.passes.length);
  $("tr-empty").classList.toggle("hidden", !!p.passes.length);
  if (!p.passes.length) {
    toast("预报时段内无成像覆盖, 可加长预报时长或更换卫星", "");
  } else {
    toast(`共 ${p.passes.length} 个覆盖时段 · TLE ${p.epoch || "?"}`, "ok");
  }
}

/* ---------------- 后端事件 ---------------- */
window.App = {
  onEvent(p) {
    switch (p.type) {
      case "log":
        logAppend(p.text);
        break;
      case "log_batch":
        (p.lines || []).forEach((t) => logAppend(t));
        break;
      case "transit_result":
        transitRender(p);
        break;
      case "progress":
        if (state.exporting || p.task === "gif" || p.task === "export") {
          setEP(p.label || "出图", p.cur, p.total);
        }
        break;
      case "export_done":
        finishExport(p);
        break;
      case "update_progress":
        if (p.phase === "download") {
          $("update-bar-fill").style.width = (p.pct || 0) + "%";
          $("update-pct").textContent = (p.pct || 0) + "%";
          $("update-status").textContent =
            `下载中 ${(p.pct || 0)}% · ${(p.cur / 1048576).toFixed(1)}/${(p.total / 1048576).toFixed(1)} MB`;
        }
        break;
      case "update_downloaded":
        if (!p.ok) {
          $("update-status").textContent = p.msg || "下载失败";
          $("update-status").style.color = "var(--err)";
          $("btn-download-update").disabled = false;
          $("btn-download-update").textContent = "重试下载";
        } else {
          $("update-status").textContent = "下载完成，正在安装…";
          $("update-status").style.color = "var(--ok)";
          toast("更新包下载完成，即将安装", "ok");
          call(() => api().install_update(p.path));
        }
        break;
      case "gif_frame":
        state.frames.frames[p.index] = p.image;
        if (state.tab === "frames") {
          if (p.index === 0) {
            $("frames-img").src = p.image;
            $("frames-img").style.display = "block";
            $("frames-empty").classList.add("hidden");
            if (!state.frames.playing) framesStartPlay();   // 首帧到达即自动播放
          }
          $("frames-info").textContent = `帧渲染中 ${p.index + 1}/${p.total}…`;
        }
        break;
      case "gif_done":
        if (p.preview) {
          state.frames.rendering = false;
          $("btn-frames-preview").textContent = "重新渲染帧";
          $("btn-frames-preview").disabled = !state.frames.assets.length;
          setStatus("就绪", false);
          if (p.ok) {
            if (!state.frames.playing) framesStartPlay();
            toast(`帧渲染完成 (${p.frames} 帧)`, "ok");
          } else {
            toast("帧渲染失败: " + (p.msg || "未知错误"), "err");
            $("frames-info").textContent = "渲染失败";
          }
        } else {
          hideEP();
          setStatus("就绪", false);
          if (p.ok) {
            toast(`GIF 已生成 (${p.frames} 帧)`, "ok");
            $("frames-info").textContent = `GIF 完成: ${String(p.path).split("\\").pop()}`;
          } else {
            toast("GIF 失败: " + (p.msg || "未知错误"), "err");
          }
        }
        break;
    }
  },
};

/* ---------------- 初始化 ---------------- */
function waitApi(attempt = 0) {
  /* 桥分两阶段注入: pywebview.api 对象先出现, 方法列表稍后才有
     必须等到具体方法存在, 否则启动早期调用会报 not a function */
  const b = window.pywebview;
  if (b && b.api && typeof b.api.map_coast === "function") {
    loadSettings();
    loadVersion();
    initBaseMap();
    return;
  }
  if (attempt < 150) setTimeout(() => waitApi(attempt + 1), 100);
  else toast("后端桥初始化失败", "err");
}
window.addEventListener("DOMContentLoaded", () => {
  /* 折叠面板 (v3 遗漏绑定导致 02/03/04 面板永远无法展开) */
  document.querySelectorAll(".panel-head[data-toggle]").forEach((h) =>
    h.addEventListener("click", () => h.closest(".panel").classList.toggle("open")));
  viewers.single = makeViewer("viewport", "preview-img", {});
  singleInit();          // 单帧绘制标签绑定 (原版遗漏导致整页无效)
  vizInit();
  framesInit();
  layersInit();
  transitInit();
  updateButtons();
  initGlobe();           // 3D 地球底座 (先于数据加载, 渲染前即有地理模型)
  waitApi();
});
