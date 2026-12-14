# AGENT_HANDOVER — 气象卫星产品解码器 项目交接文档

> 面向接手本项目的 AI agent / 开发者。读完本文即可无缝接手。
> 最后更新: 2026-12-14 · 当前未发布工作分支: v4.1.0（进行中 90%）

---

## 1. 项目速览

| 项 | 内容 |
|---|---|
| 项目名 | 气象卫星产品解码器（曾名 WeatherToolkit，v4.0.2 起更名） |
| 作者/用户 | BD1APP（业余无线电爱好者，接收风云系列 AHRPT/LRIT 数据） |
| 用途 | 解码 FY-4B/FY-2H/FY-3H/GK-2A 气象卫星数据 → 可视化/单帧出图/GIF/多图层叠加/过境计算 |
| 技术栈 | Python 3.13 + pywebview 6.2.1 (EdgeWebView2) + numpy/h5py/PIL + Three.js r160 (ESM 本地化) + sgp4 2.x |
| 形态 | PyInstaller **onedir** → Inno Setup 安装包 + 便携 zip，GitHub Release 分发 |
| 仓库 | https://github.com/BD1APP/WeatherToolkit （master，gh 已登录 BD1APP） |
| 已发布 | v1.0.0 ~ v4.0.4 全部已发布；**v4.1.0 过境计算 90% 未完成未发布**（见 §6） |

## 2. 目录布局（重要约定）

```
D:\HAM\Weather Demode\WeatherToolkit项目文件夹\   ← 源码 + git 仓库（所有开发在此）
├── src\            Python 代码 + src\ui\ (index.html/app.js/app.css/lib\three\)
├── data\           海岸线 shapefile + tle_fy3_fallback.txt (内置兜底 TLE)
├── docs\           本文档 + screenshots\
├── build_exe.bat           PyInstaller onedir (-y -D -w) → dist\fy_app\
├── build_installer.bat     一键: 打包 → ISCC installer.iss → 便携 zip → 复制产物到软件目录
├── installer.iss           Inno Setup 脚本 (中文向导, /DAPPVER=版本号传参)
├── ChineseSimplified.isl   Inno 简体中文语言包 (winget 安装不自带, 从 issrc 仓库下载)
└── requirements.txt        numpy/h5py/Pillow/pywebview/sgp4

D:\HAM\Weather Demode\WeatherToolkit\             ← 纯软件目录（用户手动放置最新版）
└── WeatherToolkit-Setup-x.y.z-x64.exe + portable zip（build_installer.bat 第 4 步自动复制到此）

用户数据: %APPDATA%\WeatherToolkit\  (fy4_settings.json / fy4_markers.json / tle_fy3.json / fy_app_diag.log)
```

**铁律**：
- git 操作、构建、发布全部在**项目文件夹**执行
- 构建/发布产物自动同步到**软件目录**（build_installer.bat 内 SOFTDIR 变量）
- **bat 文件严禁中文**（cmd 按 GBK 解析 UTF-8 中文会拆成乱码命令破坏脚本；注释回显一律英文）

## 3. 架构导览

### 前端 (src/ui/)
- `index.html`：五标签壳（可视化数据/单帧绘制/多帧连续/多图层叠加/过境计算）+ 顶部 SVG symbol 库（i-fit/i-pause/i-play/i-x）+ **importmap**（three → ./lib/three/three.module.js, three/addons/ → ./lib/three/addons/）
- `app.js`（~1500 行）：全部 UI 逻辑；`App.onEvent` 接收后端事件（log_batch/progress/gif_frame/gif_done/export_done/transit_result）
- `app.css`：深炭灰 + 柔和青蓝 (#6fbdd0) 主题；CSS 变量 token（--bg-0/1/2/3, --bg-deep, --line, --tx-0/1/2, --accent, --ok, --err, --r-s=3px, --r-m=6px）
- 3D 地球（多图层叠加页）：Three.js 球体 + 离屏 2048×1024 UV 画布（equirect = SphereGeometry 原生 UV）；**按需渲染**（G.dirty 标志，勿改回持续 rAF——会拖垮窗口拖拽）

### 后端 (src/)
| 模块 | 职责 |
|---|---|
| fy_app.py (~990 行) | js_api 桥 + 五标签全部 API + 后台任务线程 + 事件推送 |
| fy4_decode.py | FY-4B AGRI HDF 解码/渲染/真彩色/地理叠加/标点 |
| fy2_svisr.py / fy3_mersi.py / gk2a_ingest.py | FY-2 S-VISSR / FY-3 MERSI / GK-2A LRIT 解码 |
| sat_registry.py | 卫星识别 + mode_catalog (cloud/temp/vapor/tc 推荐) + GEO/LEO 分类 |
| map_composite.py | 全球拉平投影 (GEO 两遍法/FY-3 散点)、底图/海岸线、compose_stack 合成导出 |
| gif_build.py | GIF 编码 + 帧缩略 |
| colormaps.py | vapor/temp 灰度 LUT |
| transit_calc.py | **过境计算**（v4.1.0 新增）：TLE/OMM 双格式 + SGP4 星下点 + 大圆覆盖判定 |
| fy4_cities.py | 794 城市库 (name, admin, lon, lat) |

### 关键机制
- **js_api 桥**：前端 `api().xxx()` → pywebview 后台线程执行 → 复杂任务用 `threading.Thread` + `self._push("事件名", **kw)` 推送 → `App.onEvent`
- **日志**：`_logq` 队列 300ms 聚合批量推送（勿改回逐行 evaluate_js——UI 线程洪泛假死）
- **渲染**：后台线程 + `_capture_logs()` 捕获 print；ctx 缓存 `_ctx_cache`（key 含叠加要素组合）
- **目录枚举**：`load_files` 支持目录路径（os.walk 递归 → sr.detect 逐个识别）

## 4. 构建与发布 SOP

```
cd /d "D:\HAM\Weather Demode\WeatherToolkit项目文件夹"
build_installer.bat <版本号>        ← 版本号显式传参（勿依赖 git tag——旧 tag 会被取到）
```
- 产物：`installer\WeatherToolkit-Setup-<v>-x64.exe` + `dist\WeatherToolkit-<v>-win64-portable.zip`
- 自动复制两产物到 `D:\HAM\Weather Demode\WeatherToolkit\`（软件目录）
- 发布：
  ```
  git add -A && git commit -m "vX.Y.Z: ..." && git tag vX.Y.Z
  git -c http.proxy="" -c https.proxy="" push origin master --tags
  & "C:\Program Files\GitHub CLI\gh.exe" release create vX.Y.Z <setup> <zip> --title "..." --notes-file dist\release_notes.md
  ```
- gh 2.106 已 winget 装于 `C:\Program Files\GitHub CLI\`（凭据 keyring 免登录；Temp 便携版会被清理勿用）
- git push 代理挂时加 `-c http.proxy="" -c https.proxy=""`
- Inno Setup 6.7 在 `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`（脚本已探测）
- 首次 py-spy（诊断利器）：`pip install py-spy` → `py-spy dump --pid <pid>` 抓死锁线程栈

## 5. 踩坑宝典（全部实测修复，勿重蹈）

### pywebview 深坑
1. **桥死锁（v4.0.3 启动卡死根因）**：pywebview 生成 js_api 方法列表时**递归枚举后端对象所有非 `_` 开头属性**——Api 上挂 `self.window`（Window 实例）会被递归进 WinForms 原生控件 → 后台线程跨线程访问控件 → **桥注入线程与 UI 线程互等死锁**。症状：启动即"未响应" + `api.xxx is not a function`（时序竞争，"经常"而非"每次"）。修复：**窗口引用用 `_window` 下划线属性**；Api 上永远不要放非下划线的复杂对象属性
2. **waitApi 时序**：pywebview 分两阶段注入（api 空对象先出现、方法列表后到）——必须 `typeof api.map_coast === "function"` 检测具体方法存在，勿只判对象存在
3. **日志洪泛**：逐行 evaluate_js 推日志 → 多帧 GIF 渲染几百次事件打爆 UI 线程假死。修复：`_logq` 队列 300ms 聚合批量（单次上限 80 行）+ GIF 帧推送间隔 60ms
4. **3D 按需渲染**：持续 60fps rAF 会拖垮窗口拖拽（WinForms 模态循环冲突）。必须 `G.dirty` 标志 + controls change 事件驱动；纹理/相机变化后手动置 dirty

### 前端坑
5. **v3 标签化重写遗漏**：折叠面板 `.panel-head[data-toggle]` 事件绑定丢失 → 面板永不展开（用户"列表树无法点击"根因）；重写 UI 时逐按钮核对绑定
6. **viewport 类**：`#viewport` 缺 `viewer-vp` class → 无 overflow:hidden → 4000px 预览巨图溢出盖住整页 → "渲染后所有按钮点不动"。修：视口必须 `class="viewer-vp"`，img 直接做其子元素
7. **spec=null 传后端**：推荐模式 spec=null → 后端 `int(spec)` 崩。flatten_layer 已在入口解析推荐通道（mode_catalog）
8. **图层合成导出**：曾有 `len(imgs)` NameError（imgs 未定义）——导出函数变量名自查

### 数据/编码坑
9. **CelesTrak**：`GROUP=weather` 含 FY-3 全系列（**命名 `FENGYUN 3x` 非 `FY-3x`**，正则过滤用 FENGYUN）；`GROUP=fengyun` 不存在；同 GROUP 2 小时限流（CATNR 直查不受限）；响应 CRLF + 块间空行 → 必须 `_norm_text` 规范化 + 行过滤（transit_calc 已处理）
10. **SGP4**：星下点经度必须减 GMST（`280.46061837 + 360.98564736629*(jd-2451545)` 度）；OMM 用 `sgp4.omm.initialize(sat, fields, WGS72)` 官方解析（勿手写单位转换）；TLE 兜底文件行间有空行 → 解析后过滤空行
11. **pywebview 桥属性白名单**：js_api 后端方法的返回值必须是可 JSON 序列化 dict（不要返回 numpy 类型）
12. **数据目录**：设置/标点/日志一律 `%APPDATA%\WeatherToolkit\`（Program Files 只读）；旧文件启动时自动迁移（_migrate_legacy）
13. **用户数据会移动**：样例数据目录路径会变（用户整理过盘），冒烟脚本路径先 Glob 确认存在

### 其它
14. **PyInstaller**：onedir 重构建需 `-y`（否则 dist 目录非空拒绝）；产物 `dist\fy_app\fy_app.exe + _internal\`
15. **winget**：msstore 源证书报错加 `--source winget`
16. **探针**：GK2A 夜半球近红外（CH.86）全黑属正常；FY-3 granule 无城市点/无固定盘面几何

## 6. 进行中工作 — v4.1.0 过境计算（90%，未提交）

### 已完成（实测通过）
- `src/transit_calc.py`：TLE/OMM 双格式获取（fetch_tle 自动回退）→ Satrec → 星下点（GMST 修正）→ 大圆覆盖两遍扫描
- `data/tle_fy3_fallback.txt`：FY-3A~H 8 颗，纪元 2026-12-11
- `src/fy_app.py`：`transit_tle_update/transit_tle_status/transit_calc/_transit_job` 四个方法已写入（设置 API 前）
- `src/ui/index.html`：第 5 标签「过境计算」tabbar + page-transit 完整结构
- `src/ui/app.js`：`transitInit/transitFillCities/transitTleStatus/transitTleUpdate/transitCalc/transitRender` + onEvent `transit_result` case + DOMContentLoaded 挂载
- 冒烟：北京 48h → 37 弧段 / 0.3s；刈幅-时长物理吻合

### 待办（接手即做）
1. **app.css** 加 `#page-transit` 样式：`.transit-layout{flex 布局}` `.tr-form{padding 10px 12px}` `.tr-result{position:relative;flex:1;overflow:auto}` `.tr-table{等宽字体时间列; th/td padding 6px 10px; border-bottom var(--line-soft)}`（复用 tab-side/panel/check/field-label 现有样式即可）
2. **build_exe.bat**：DATA 行加 `--add-data "%~dp0data\tle_fy3_fallback.txt;."`
3. `python -m compileall src`（或 compile() 检查）+ `node --check src/ui/app.js`
4. 源码版启动目检（过境标签：城市下拉/定位/计算/表格/TLE 更新闭环）
5. 构建 v4.1.0 → 便携版启动回归（v4.0.3 教训：验证启动不卡死）→ commit/push/tag/Release（notes: 过境计算功能说明 + 刈幅口径 VIRR 2800km / MERSI-II 1450km + TLE 来源 CelesTrak weather 组）

### 未提交变更清单（git status）
- M requirements.txt（+sgp4）/ M src/fy_app.py / M src/ui/app.js / M src/ui/index.html
- ?? src/transit_calc.py / ?? data/tle_fy3_fallback.txt

## 7. 规划中的下一步（未开始）

**v4.2.0 — apple-design GUI 彻底重构**（完整计划见 `.trae/documents/v410-finish-and-apple-gui-redesign.md` 阶段 2，要点）：
- apple-design 五镜头评审（可达性→桌面惯例→视觉工艺→交互→文案），参考加载清单与评审焦点已预判：
  - 次要文字对比度 ~2.9:1（--tx-2 #6a7073 on --bg-1，低于 4.5:1）
  - 字号 11-12.5px 低于桌面默认 13pt；22px 命中区；全 px 无 rem；focus-visible 覆盖不全
- token 系统重定义（色彩+对比度实测用 `apple-design/scripts/contrast.mjs`、字阶、间距网格、签名元素）
- **两条原则**：保留深炭灰+青蓝专业工具气质（不模板化）；纯视觉层改动（app.css + index.html 结构，不动业务 JS）
- 顺序：可达性 → 桌面惯例 → 工艺 → 抛光；不引入浅色模式与毛玻璃

## 8. 验证命令速查

```powershell
# 语法
python -c "compile(open(r'src\fy_app.py', encoding='utf-8').read(), 'fy_app.py', 'exec'); print('OK')"
node --check src\ui\app.js
# 过境计算冒烟（路径按现数据位置调整）
python -c "import sys; sys.path.insert(0,'src'); import transit_calc as tc; d,s=tc.load_tle(r'%APPDATA%\WeatherToolkit'); print(tc.tle_epoch(d))"
# 启动卡死诊断
py-spy dump --pid <fy_app_pid>
# 打包+发布
build_installer.bat <版本>
```

## 9. 用户上下文与偏好

- 业余无线电爱好者（呼号 BD1APP），接收风云系列数据（LRIT/AHRPT），关心接收可用性与成像覆盖
- 反馈习惯：截图/录屏 + 简短描述；**反复强调实测**——"点了没反应"类问题必须给可验证证据（v4.0.3 教训：py-spy 抓栈实锤）
- 发布节奏：改完即发（构建→Release 全流程一次会话内完成）
- 界面语言中文；代码注释中文（bat 除外）
- 回复语言中文；行动偏好"少问多做+实测闭环"
