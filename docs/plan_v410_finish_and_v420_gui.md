# 计划：完成 v4.1.0 过境计算 + apple-design GUI 彻底重构

用户指示：继续完成当前任务（v4.1.0 过境计算，已批准计划 [v410-transit-tab-plan.md](file:///c:/Users/dell/Documents/Trae-CN/default/.trae/documents/v410-transit-tab-plan.md) 并实现过半），完成后用 apple-design skill 彻底重构 GUI 设计。两阶段串行执行。

---

## 阶段 1：完成 v4.1.0 过境计算（复用已批准计划，进度过半）

### 已完成（本次会话实测通过）
- sgp4 库安装 + requirements.txt 更新
- 内置兜底 TLE：`data/tle_fy3_fallback.txt`（FY-3A~H 全 8 颗，当日历元 2026-12-11）
- `src/transit_calc.py` 完整模块：TLE/OMM 双格式（sgp4 官方 `omm.initialize`）、星下点 GMST 修正、两遍扫描（30s 粗扫 + 5s 细化）、大圆覆盖判定
- **核心冒烟**：北京 48h → 37 个覆盖弧段、**0.3 秒**、时长/刈幅物理吻合（1450km 星 ~200-300s、2800km 星 ~400-600s）

### 剩余工作
1. **fy_app.py 新 API**（置于设置 API 之前）：
   - `transit_tle_update()`：fetch_tle → save_tle_cache → `{ok, count, format, epoch}`
   - `transit_tle_status()`：`{ok, source, count, epoch, format}`（source: cache/builtin/none）
   - `transit_calc(lat, lon, sats, hours)`：坐标校验 + busy 锁 + 后台线程 → `_push("transit_result", ok, passes, epoch, source)`
   - `_transit_job()`：load_tle → build_satrecs → 按勾选过滤 → passes → 推事件；异常推 `{ok:False, msg}`
2. **index.html**：tabbar 第 5 项「过境计算」(data-tab="transit")；`<section id="page-transit">`：左 `tab-side`（01 选点：城市下拉+经纬度输入+定位本机；02 卫星：FY-3A~H checkbox，3D/E/F/G/H 默认勾选；03 参数：时长 select 24h/48h/3d/7d + 「计算过境」+「更新 TLE」+ TLE 状态行）；右侧结果表格 + 空态
3. **app.js**：`transitInit()` 挂入 DOMContentLoaded；城市下拉填充/回填坐标；定位（locate_ip）；计算按钮（禁用+状态条）→ `api().transit_calc(...)`；`App.onEvent` 加 `case "transit_result"` 渲染表格；「更新 TLE」→ `transit_tle_update` → 刷新状态行；UTC→本地时间显示
4. **app.css**：`#page-transit` 布局 + 结果表格样式（等宽时间列）
5. **build_exe.bat**：`--add-data` 加 `%~dp0data\tle_fy3_fallback.txt;.`
6. 冒烟（源码版 UI 闭环：选点→计算→表格→TLE 更新）→ 构建 v4.1.0 → exe 内 sgp4 验证 → commit/push/tag/Release

---

## 阶段 2：apple-design GUI 彻底重构（v4.2.0）

### 定位与约束
- 平台：pywebview 6.2.1 桌面应用（Web 技术栈）→ apple-design **Desktop 轨道**（`cross-platform.md`）：菜单栏/命令可达、hover 与键盘反馈、语义色、`rem` 缩放、平台真实窗口 chrome
- **保留专业工具气质**：当前深炭灰 + 柔和青蓝的 SatDump 血统是设计的 point of view，重构目标是 **HIG 合规与工艺提升**，不是推翻成通用模板（apple-design Craft 镜头要求）
- **纯视觉层重构**：app.css 全面改写 + index.html 结构微调；**不动业务 JS 逻辑**（防功能回归）；v4.1.0 新标签页一并纳入
- 空态/进度/toast 等反馈机制已有，评审后保留或改良

### 2.1 Review（评审先行，产出评审报告）
按 apple-design 规则加载 8-12 参考：
- 常载：`accessibility.md` `layout.md` `typography.md` `color.md` `designing-for-macos.md` `cross-platform.md`
- 屏幕相关：`dark-mode.md` `windows.md` `toolbars.md` `tab-views.md` `sidebars.md` `buttons.md` `text-fields.md` `feedback.md`
- 五镜头审计（可达性→平台惯例→视觉工艺→交互→文案），对照参考引用页+标题
- 已预判的评审焦点（执行时逐一实测数值）：
  - **对比度**：次要文字 `--tx-2 #6a7073` on `--bg-1 #242628` 估算 ~2.9:1，低于 4.5:1 底线（可达性 Critical/High）
  - **字号**：主体 11-12.5px，低于桌面默认 13pt（HIG typography）
  - **命中区**：22px 删除按钮等低于桌面 20-28pt 最小值
  - **rem 缩放缺失**：全 px 硬编码，文字不随系统缩放（可达性）
  - **键盘可达性**：focus-visible 覆盖不全
  - 桌面惯例：右键菜单 ✓ 已有；hover 反馈部分缺失；命令不可从菜单栏到达（pywebview WinForms 菜单可行性评估，成本高则降级记录）
- 评审报告按 apple-design 模板输出（Summary/Critical/Improvements/Craft notes/What works/Platform notes）

### 2.2 Improvement（重设计实施）
1. **token 系统重定义**（先于布局）：
   - 色彩：5-6 个命名角色（surface/content/accent/signal），深色变体 + 对 surface 的对比度数值（用 skill 的 `scripts/contrast.mjs` 校验）
   - 字体：字阶重定（主体 ≥13px、层级由字重与尺寸共同承载）、数据列保留等宽
   - 布局：间距令牌化（4px 基数网格）、`rem` 化文字尺寸
   - 签名元素：明确一个记忆点（如 3D 地球 + 状态条时间序列），周边保持安静
2. **实施序列**（apple-design 规定）：可达性修复 → 桌面惯例 → 工艺 → 抛光
3. **具体化改动**：每个 finding 落到精确值（颜色 hex+对比度、字阶、组件属性），不做"改善观感"式模糊修改
4. **Craft 再审**：删一个配饰；确认质量底线（最小宽度、键盘焦点可见、reduced-motion/最大字号存活）
5. 版本 v4.2.0：构建 → 源码版目检（对照评审报告逐项核销）→ commit/push/tag/Release

## 假设与决策
- 阶段 2 不引入轻拟态/毛玻璃（Liquid Glass 仅限浮动功能层，专业深色工具慎用）
- 不做浅色模式（接收站夜间使用场景为主，深色为唯一主题；评审确认深色语义色合规即可）
- pywebview 菜单栏（HIG desktop 惯例）若实现成本高，记录为限制而非硬性项
- GUI 重构期间不改任何 Python 行为代码

## 验证
- 阶段 1：过境 UI 闭环冒烟（选点→计算→表格→TLE 更新）；exe 内 sgp4 导入验证；北京/极点/7 天边界复测
- 阶段 2：`contrast.mjs` 全部文字对通过；评审报告 Critical/High 逐项核销；源码版目检五标签一致性；构建后便携版启动回归（v4.0.3 教训：启动+桥注入验证）
