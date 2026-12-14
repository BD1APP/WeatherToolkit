# v4.1.0 计划：新增「过境计算」标签页（FY-3 全系列成像覆盖预报）

## 概要

新增第 5 个标签页「过境计算」：选点（城市下拉 / 手动经纬度 / IP 定位）→ 勾选 FY-3 系列卫星 → 按**成像覆盖口径**（MERSI/VIRR 刈幅真正扫过选点的时段）计算未来 48h（可选 24h/48h/3d/7d）过境时段列表。

技术路线：**TLE + SGP4**（专业精确，业余无线电接收标准做法）。TLE 来源已实测验证：CelesTrak `gp.php?GROUP=weather&FORMAT=tle` 单请求含 FY-3A~H 全系列（命名 `FENGYUN 3x`）+ FY-2/4；本地缓存 + 内置兜底。

用户已确认口径：**仅成像覆盖**（不做纯接收可见性）、**默认 48h 可调**。

## 现状分析（探索结论）

- 架构：pywebview 6.2.1 + 四标签页（index.html tabbar/pages + app.js switchTab）；后端 js_api 桥（注意 v4.0.3 教训：Api 属性避免非下划线复杂对象）
- 可复用：`CITY_LIST`（794 城市，fy4_cities.py 四元组）、`get_cities()`/`locate_ip()` API、`tab-side` 左栏 UI 模式、后台线程 + `App.onEvent` 事件推送模式（gif_job 同款）
- 依赖：`sgp4` 未安装（需 pip + requirements.txt + PyInstaller 打包）
- CelesTrak 实测：`GROUP=weather` 有效（223 行）；`GROUP=active` 2.6MB 有效但 2 小时限流重复下载；`GROUP=fengyun` 不存在；卫星命名 `FENGYUN 3x`（非 `FY-3x`）

## 改动方案

### A. 新模块 src/transit_calc.py（纯计算，无 UI 依赖）

1. **TLE 管理（含 TLE 弃用预案）**
   - 背景：CelesTrak 已宣布 TLE 格式将逐步停用、转向 GP/OMM，但两者目前并行分发。方案做双格式支持实现无感过渡
   - `fetch_tle()`: 下载 `gp.php?GROUP=weather&FORMAT=tle`（UA 头），正则过滤 `^FENGYUN 3` 三行组 → `{name: [l1, l2]}`；**失败时自动回退 `FORMAT=json`（OMM）路径**（HTTP 404/解析失败/响应不含有效 TLE 均触发）
   - `_omm_to_satrec(omm_json)`: OMM 字段 → `Satrec.sgp4init` 直接初始化（单位转换：MEAN_MOTION rev/day→rad/min、EPOCH ISO→儒日、角度→弧度、BSTAR 原值；实现时以库源码签名为准），输出与 TLE 路径统一的 `{name: Satrec}`；**OMM 结果校验**：初始化后跑一次 sgp4 求星下点非 NaN 才接受
   - `load_tle()`: 优先级 = `%APPDATA%\WeatherToolkit\tle_fy3.json` 缓存 → `data/tle_fy3_fallback.txt`（内置兜底，发布时抓取当日数据写入）→ 异常抛出友好错误；缓存 JSON 记录 `format` 字段（tle/omm）与纪元
   - `save_tle_cache()` / `tle_epoch()`（显示 TLE 数据新旧，OMM 用 EPOCH 字段）
   - 解析层隔离：TLE 与 OMM 都收敛为 `Satrec` 对象，`passes()` 只依赖 Satrec —— 将来 CelesTrak 真停 TLE，仅下载参数变化，上层零改动
2. **过境计算 `passes(lat, lon, sat_names, hours, tles, widths)`**
   - 每星初始化 `sgp4.api.Satrec.twoline2rv(l1, l2)`
   - 两遍扫描：粗扫 30s 步长全窗口 → 星下点与目标**大圆距离** < 刈幅/2 + 100km 余量的候选弧段 → 细化 5s 步长精确定位弧段首末
   - 刈幅常量表（**可调**，放模块顶部 dict）：FY-3A/B/C VIRR=2800km；FY-3D/E/F/G/H MERSI-II/LL=1450km
   - 输出每星弧段列表：`[{sat, start_utc, end_utc, dur_s, min_dist_km, tca_utc}]` 按开始时间排序
   - 时间用 UTC 内部计算，前端转本地显示
3. 性能预算：48h×8 星粗扫 13.8k 次 SGP4 调用（sgp4.api C 加速 ~50µs/次）≈ 1-2 秒

### B. fy_app.py 新 API（沿用后台线程 + 事件模式）

- `transit_tle_update()`: 调 `transit_calc.fetch_tle` + `save_tle_cache` → 返回 `{ok, count, epoch}`；失败返回中文错误（限流/断网）
- `transit_tle_status()`: 缓存来源（缓存/内置/无）+ 纪元日期 + 卫星数
- `transit_calc(lat, lon, sats, hours)`: busy 锁 + `threading.Thread` → `transit_calc.passes(...)` → `self._push("transit_result", passes=[...], epoch=...)`；异常 → `transit_result(ok=False, msg)`
- 城市下拉复用 `get_cities()`；定位复用 `locate_ip()`；坐标校验（lat∈[-90,90], lon∈[-180,180]）

### C. 前端第 5 标签

- **index.html**：tabbar 加 `<button class="tab" data-tab="transit">过境计算</button>`；新增 `<section id="page-transit" class="page">`（`transit-layout`：左 `tab-side` + 右结果区）
  - 左栏三面板：01 选点（城市下拉 `#tr-city` + 经度/纬度输入 `#tr-lon/#tr-lat` + 「定位本机」）；02 卫星（FY-3A~H 八个 checkbox，**3D/E/F/G/H 默认勾选**，3A/B/C 退役默认不勾）；03 参数（时长 select 24h/48h/3d/7d 默认 48h）+ 「计算过境」primary 按钮 + 「更新 TLE」按钮 + TLE 状态行（来源/纪元）
  - 右侧：`#transit-empty` 空态 → 结果表格（列：卫星/开始/结束/时长/最近星下点距离/时次）；表格行按卫星着色（沿用 --accent 系）；空态文案「选择地点与卫星后点击计算」
- **app.js**：`transitInit()`（DOMContentLoaded 挂入）：城市下拉填充（复用 get_cities）、选城市回填经纬度、定位按钮（locate_ip 回填）、计算按钮 → `api().transit_calc(...)`（按钮置禁用 + 状态条"计算中…"）、`App.onEvent` 加 `case "transit_result"`（渲染表格 / toast 错误）、更新 TLE 按钮 → `transit_tle_update` → 刷新状态行、`switchTab` 无需特判（无 WebGL）
- **app.css**：复用 tab-side/panel/std-btn/表格样式，新增 `#page-transit .tr-table` 简洁表格样式（等宽字体时间列）
- 时间显示：UTC → 本地时 `new Date(...)` 格式 `MM-dd HH:mm:ss`

### D. 依赖与打包

- `requirements.txt` 加 `sgp4>=2.1`
- build_exe.bat 无需改（PyInstaller hooks_contrib 自带 sgp4 hook；验证构建后 `_internal` 内含 sgp4）
- `data/tle_fy3_fallback.txt`：执行阶段从 GROUP=weather 抓取当日 TLE 写入（若遇 2h 限流，用 CATNR=43010 等逐星抓取兜底；再失败则标注"TLE 兜底待下次构建"，运行时依赖网络/缓存）

### E. 版本与发布

- v4.1.0（新功能标签页）：构建 → 验证 → commit/push/tag → Release

## 假设与决策

- 判定口径仅**成像覆盖**（用户确认）；不做接收可见性（仰角）列
- 刈幅常量按星型固定（VIRR 2800 / MERSI-II 1450），写在 transit_calc.py 顶部便于用户后续修正
- 退役卫星（3A/B/C）默认不勾选但保留可算（历史用途/爱好者）
- TLE 刷新不做自动定时，仅手动「更新 TLE」+ 启动时缓存读取（CelesTrak 2h 限流，手动刷新足够）
- 手动粘贴 TLE 不做（用户接收站有网络；需要时后续迭代）

## 验证

1. **单元冒烟**：用抓取的真 TLE 对已知点（如北京 39.9, 116.4）算 48h FY-3D 过境，人工核对弧段数合理性（太阳同步轨道约每日 2-3 次覆盖弧段）；与 CelesTrak/heavens-above 公开预报对比时段偏差 < ±2min
2. **边界**：极点 (89, 0)、(0, 0)、7 天窗口、单星、全部退役星
3. **UI 闭环**：城市选择回填坐标、IP 定位、计算按钮状态、表格渲染、TLE 更新与状态显示
4. **打包**：PyInstaller 后 sgp4 可用（exe 内跑 transit_calc 冒烟）
5. 发布 v4.1.0（Setup + 便携 zip 挂 Release，同步软件目录）
