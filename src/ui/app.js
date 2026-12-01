/* WeatherToolkit 前端交互 (pywebview js_api 桥) */
"use strict";

const $ = (id) => document.getElementById(id);

const state = {
  file: null,
  info: null,
  channels: [],
  groups: [],
  composites: null,
  previewSpec: null,        // int 通道号 | 'tc'
  selected: new Set(),      // 批量勾选通道号
  opts: { map: false, bar: false, cloud: false, mark: false, ir_color: false },
  markers: [],
  cities: [],
  zoom: 1, panx: 0, pany: 0,
  exporting: false,
  rendering: false,
  logCount: 0,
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
  if (!window.pywebview || !window.pywebview.api) {
    throw new Error("后端桥未就绪");
  }
  return window.pywebview.api;
}

async function call(fn) {
  try {
    return await fn();
  } catch (e) {
    toast(String(e), "err");
    return { ok: false };
  }
}

/* ---------------- 折叠面板 ---------------- */
document.querySelectorAll("[data-toggle]").forEach((head) => {
  head.addEventListener("click", () => {
    head.parentElement.classList.toggle("open");
  });
});

/* ---------------- 进度条 ---------------- */
function setPP(label, pct) {
  $("preview-progress").classList.remove("hidden");
  $("pp-label").textContent = label;
  $("pp-fill").style.width = (pct == null ? 30 : pct * 100) + "%";
}
function hidePP() {
  $("preview-progress").classList.add("hidden");
}
function setEP(label, cur, total) {
  $("export-progress").classList.remove("hidden");
  $("ep-label").textContent = label;
  $("ep-count").textContent = `${cur}/${total}`;
  $("ep-fill").style.width = (total ? (cur / total) * 100 : 0) + "%";
}
function hideEP() {
  $("export-progress").classList.add("hidden");
}

/* ---------------- 预览画布 ---------------- */
function clampPan() {
  /* 平移钳制: 图像任何时刻都不能被拖出预览窗口
     (图像大于窗口时边缘不得越过窗口边; 小于窗口时锁定居中) */
  const img = $("preview-img");
  const vp = $("viewport");
  if (!img.naturalWidth || !vp.clientWidth) return;
  const w = img.naturalWidth * state.zoom;
  const h = img.naturalHeight * state.zoom;
  const mx = Math.max(0, (w - vp.clientWidth) / 2);
  const my = Math.max(0, (h - vp.clientHeight) / 2);
  state.panx = Math.min(mx, Math.max(-mx, state.panx));
  state.pany = Math.min(my, Math.max(-my, state.pany));
}

function applyTransform() {
  clampPan();
  const el = $("preview-img");
  // 图像锚定在视口中心: translate(-50%,-50%) 以自身尺寸居中, 再叠加平移/缩放
  el.style.transform =
    `translate(-50%, -50%) translate(${state.panx}px, ${state.pany}px) scale(${state.zoom})`;
  $("zoom-ind").textContent = Math.round(state.zoom * 100) + "%";
}
window.addEventListener("resize", applyTransform);

function setStatus(text, busy) {
  const el = $("st-status");
  el.textContent = text;
  el.classList.toggle("busy", !!busy);
}

function fitScale() {
  /* 图像恰好完整占据预览窗口的比例 (缩小下限) */
  const img = $("preview-img");
  const vp = $("viewport");
  if (!img.naturalWidth || !vp.clientWidth) return 1;
  return Math.min(vp.clientWidth / img.naturalWidth,
                  vp.clientHeight / img.naturalHeight);
}

function fitPreview() {
  if (!$("preview-img").naturalWidth) return;
  state.zoom = Math.min(fitScale(), 1);
  state.panx = 0; state.pany = 0;
  applyTransform();
}

(function initPanZoom() {
  const vp = $("viewport");
  vp.addEventListener("wheel", (e) => {
    e.preventDefault();
    const f = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    // 缩放下限: 图像刚好占据预览窗口 (fitScale), 不强制放大超过 1:1
    const floor = Math.min(fitScale(), 1);
    const nz = Math.min(12, Math.max(floor, state.zoom * f));
    // 以光标为中心缩放
    const r = vp.getBoundingClientRect();
    const cx = e.clientX - r.left - r.width / 2;
    const cy = e.clientY - r.top - r.height / 2;
    state.panx = cx - (cx - state.panx) * (nz / state.zoom);
    state.pany = cy - (cy - state.pany) * (nz / state.zoom);
    state.zoom = nz;
    applyTransform();
  }, { passive: false });
  let drag = null;
  vp.addEventListener("mousedown", (e) => {
    drag = { x: e.clientX, y: e.clientY, px: state.panx, py: state.pany };
    vp.classList.add("dragging");
  });
  window.addEventListener("mousemove", (e) => {
    if (!drag) return;
    state.panx = drag.px + e.clientX - drag.x;
    state.pany = drag.py + e.clientY - drag.y;
    applyTransform();
  });
  window.addEventListener("mouseup", () => {
    drag = null;
    vp.classList.remove("dragging");
  });
  $("btn-fit").addEventListener("click", fitPreview);
  $("btn-1to1").addEventListener("click", () => {
    state.zoom = 1; state.panx = 0; state.pany = 0; applyTransform();
  });
})();

/* ---------------- 数据源 ---------------- */
async function pickAndLoad(p) {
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
      const pv = document.createElement("span");
      pv.className = "pv";
      pv.textContent = "预览";
      row.append(cb, lbl, wave, desc, pv);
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

/* ---------------- 预览渲染 ---------------- */
function buildOpts() {
  return {
    map: state.opts.map,
    bar: state.opts.bar,
    cloud: state.opts.cloud,
    mark: state.opts.mark,
    ir_color: state.opts.ir_color,
    markers: state.opts.mark
      ? state.markers.map((m) => [m.name, m.lon, m.lat, m.color])
      : null,
  };
}

async function renderPreview() {
  if (!state.file || state.previewSpec == null || state.rendering) return;
  state.rendering = true;
  $("btn-preview").disabled = true;
  setStatus(`渲染预览 ${specLabel(state.previewSpec)}…`, true);
  setPP(`渲染预览: ${specLabel(state.previewSpec)} …`, null);
  try {
    const res = await call(() =>
      api().render_preview(state.file, state.previewSpec, buildOpts()));
    if (res && res.ok) {
      const img = $("preview-img");
      img.onload = fitPreview;
      img.src = res.image;
      img.style.display = "block";
      $("empty-state").style.display = "none";
      state.zoom = 1; state.panx = 0; state.pany = 0;
      applyTransform();
      const m = res.meta || {};
      $("stage-label").textContent =
        `${specLabel(state.previewSpec)}${m.kind ? " [" + m.kind + "]" : ""}`;
      $("stage-meta").textContent =
        `${m.label || ""}  ${m.info || ""}  ${state.info ? state.info.sat : ""} ${state.info ? state.info.stamp : ""}`;
      setStatus("预览完成", false);
    } else if (res && res.busy) {
      toast("任务进行中, 请稍候");
    } else if (res && res.msg) {
      toast(res.msg, "err");
      logAppend("!! 预览失败: " + res.msg);
    }
  } finally {
    hidePP();
    state.rendering = false;
    $("btn-preview").disabled = false;
    if ($("st-status").textContent.startsWith("渲染")) setStatus("就绪", false);
  }
}

function specLabel(spec) {
  if (spec === "tc") return "真彩色合成";
  const c = state.channels.find((x) => x.num === Number(spec));
  return c ? c.label : String(spec);
}

/* ---------------- 叠加要素 ---------------- */
function bindOpt(id, key, after) {
  $(id).addEventListener("change", (e) => {
    state.opts[key] = e.target.checked;
    if (after) after(e.target.checked);
    renderPreview();
  });
}
bindOpt("opt-map", "map");
bindOpt("opt-bar", "bar");
bindOpt("opt-cloud", "cloud");
bindOpt("opt-ir-color", "ir_color");
let _mkInitDone = false;
function ensureMarkersInit() {
  if (_mkInitDone) return;
  _mkInitDone = true;
  initMarkers();               // 标点城市库延迟加载 (避免拖慢启动)
}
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

/* ---------------- 输出设置 ---------------- */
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
  if (state.file) pickAndLoad(state.file);   // 刷新默认输出目录
}

$("out-mode").addEventListener("change", () => {
  $("custom-dir-row").classList.toggle("hidden", $("out-mode").value !== "custom");
  saveSettings();
});
$("btn-custom-dir").addEventListener("click", async () => {
  const res = await call(() => api().select_dir());
  if (res && res.ok) {
    $("custom-dir").value = res.path;
    saveSettings();
  }
});
$("btn-geo-file").addEventListener("click", async () => {
  const res = await call(() => api().select_file());
  if (res && res.ok) {
    $("geo-file").value = res.path;
    saveSettings();
  }
});

/* ---------------- 文件 / 目录选择 ---------------- */
$("btn-file").addEventListener("click", () => pickAndLoad());

/* ---------------- 出图 ---------------- */
function updateButtons() {
  const has = !!state.file;
  $("btn-preview").disabled = !has || state.rendering;
  $("btn-export-all").disabled = !has || state.exporting;
  updateSelectedCount();
}

$("btn-preview").addEventListener("click", renderPreview);

$("btn-render-selected").addEventListener("click", async () => {
  if (!state.file || !state.selected.size) return;
  const specs = [...state.selected].sort((a, b) => a - b)
    .map((n) => ({ spec: n }));
  await runExport(specs);
});

$("btn-export-all").addEventListener("click", async () => {
  if (!state.file || state.exporting) return;
  const plan = await call(() => api().export_plan(state.file));
  if (plan && plan.ok) {
    await runExport(plan.specs, plan.outdir);
  } else if (plan && plan.msg) {
    toast(plan.msg, "err");
  }
});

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
    // export_done 事件负责收尾; 长时兜底防卡死
    setTimeout(() => {
      if (state.exporting) finishExport();
    }, 600000);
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

/* ---------------- 后端事件 ---------------- */
window.App = {
  onEvent(p) {
    switch (p.type) {
      case "log":
        logAppend(p.text);
        break;
      case "progress":
        if (state.exporting) {
          setEP(p.label || "出图", p.cur, p.total);
        } else if (p.task === "render" || p.task === "decode") {
          setPP(p.label || "渲染中…", p.total ? p.cur / p.total : null);
        }
        break;
      case "render_state":
        if (p.state === "start") setPP("渲染预览…", null);
        if (p.state === "done" || p.state === "error") hidePP();
        break;
      case "export_done":
        finishExport(p);
        break;
    }
  },
};

/* ---------------- 日志抽屉 ---------------- */
$("btn-log").addEventListener("click", () => {
  const d = $("log-drawer");
  d.classList.toggle("collapsed");
  if (!d.classList.contains("collapsed")) {
    $("log-count").textContent = 0;
    state.logCount = 0;
  }
});
$("btn-log-clear").addEventListener("click", () => {
  $("log-box").textContent = "";
});

/* ---------------- 初始化 ---------------- */
function waitApi(attempt = 0) {
  if (window.pywebview && window.pywebview.api) {
    loadSettings();              // 标点/城市库按需延迟加载
    return;
  }
  if (attempt < 100) setTimeout(() => waitApi(attempt + 1), 100);
  else toast("后端桥初始化失败", "err");
}
window.addEventListener("DOMContentLoaded", () => waitApi());
