# Design review: 气象卫星产品解码器 GUI (v4.1.0 → v4.2.0 重构依据)

> 评审方法：apple-design skill 五镜头。平台 = 桌面（pywebview 6.2.1 / EdgeWebView2，Web 技术栈），按 `designing-for-macos.md` + `cross-platform.md` 翻译为 CSS/Web 术语。
> **素材限制**：`docs/screenshots/` 内 4 张是卫星渲染成果图（云图/真彩色/地理叠加），不是 GUI 界面截图。本文对比度按 `app.css` 的 hex 值用 `scripts/contrast.mjs` 实测（非 JPEG 采样）；布局/层次从 `index.html` DOM 与 `app.js` 插入结构推断；命中区按 CSS 计算值判断。动态交互态（hover/focus 实际观感）需源码版目检确认。
> 用户目标：按文档阶段 2 彻底重构 GUI，但保留深炭灰 + 青蓝专业工具气质（不推翻成通用模板），纯视觉层改动、不动业务 JS。

## Summary

整体评级：**Needs work**。这是一个功能密度高、层次清晰的业余无线电专业工具，深炭灰 + 柔和青蓝的配色是有真实 point of view 的 SatDump 血统，应当保留。但存在 1 项 Critical 可达性缺陷（弱文本对比度全线低于 WCAG AA 底线）与若干 High（字号低于桌面默认、无 rem 缩放、focus 覆盖不全），使它在可读性与键盘可用性上不达标。重构方向是 HIG 合规与工艺提升，不是换皮。设计主题：一屏之内把卫星数据的「选择—解码—出图」 Sherman 式工作流压缩到五个标签；最值得被记住的是 3D 地球 + 状态条时间序列这条视觉签名，周边应尽量安静。

## Critical

- **弱文本对比度全线不达标**（`accessibility.md › Vision`：`Up to 17 pts: 4.5:1`；`dark-mode.md › Dark Mode colors`：小字力争 7:1）
  - **What（实测）**：`--tx-2 #6a7073` 在 `--bg-0 #2a2c2e` = **2.79:1**、在 `--bg-1 #242628` = **3.02:1**、在 `--bg-2 #313335` = **2.52:1**，全部低于 4.5:1。该 token 被 `.hint`(11px)、`.field-label`(11px)、`.panel-no`(10.5px)、`.cgroup-note`(10.5px)、`.asset-no`/`.asset-sub`(10px)、`.ep-label`、状态条、日志等 **大量小字** 使用——正是最需要对比度的地方。
  - **Why**：`color.md › Best practices` 要求颜色在所有外观下可辨，`accessibility.md › Vision` 明确 WCAG AA 底线。弱文本不是装饰，是信息层级的一部分。
  - **Fix**：`--tx-2` → `#979da0`（实测 bg0 5.10:1 / bg1 5.53:1 / bg2 4.62:1，全部达标，且仍比 `--tx-1 #9aa0a3` 略暗、保持三级层次）。

## Improvements

- **[High] 主体字号低于桌面默认**（`typography.md › Ensuring legibility`：macOS 默认 13pt、最小 10pt；`accessibility.md › Vision`：避免小字用细字重）
  - **What**：`body` 12.5px，`input/select` 12px，`.hint` 11px，`.panel-no`/`.cgroup-note`/`.asset-sub` 10-10.5px，处于或逼近 10pt 底线；密集面板下可读性吃紧。
  - **Fix**：主体提到 13-14px（桌面默认带），辅助文字不低于 11px；层级靠字重（600/400）与尺寸共同承载，不靠更细的字重。

- **[High] 全 px 硬编码，无 rem 缩放**（`accessibility.md › Vision`：支持文字放大至少 200%；`cross-platform.md › Tokens per framework`：Web 用 `rem`）
  - **What**：`app.css` 几乎所有字号是 px，WebView2 的系统文字缩放不会带动界面文字。
  - **Fix**：把字号 token 化并用 `rem`（root 16px），至少覆盖 body/标题/表单/表格；布局在放大 200% 时不截断关键层级。

- **[High] accent-dim 作为文本/焦点色对比度不足**（实测 `accent-dim #4f93a6` on `--bg-2 #313335` = **3.66:1**）
  - **What**：用于 `input:focus` 边框与部分 hover 强调。作为焦点指示器在提升面上偏暗。
  - **Why**：`focus-and-selection.md › Best practices` 要求焦点在平台上清晰可见。
  - **Fix**：文本/焦点语义的 accent → `#6aa8ba`（实测 bg1 5.73:1 / bg2 4.79:1）；纯装饰性边框可保留原值或一并统一。

- **[Medium] focus-visible 覆盖不全**（`focus-and-selection.md › Best practices`、`accessibility.md › Speech`：桌面全键盘可达）
  - **What**：当前仅 `input:focus, select:focus` 改边框色；`.tab`、`.std-btn`、`.primary-btn`、`.ghost-btn`、`.panel-head`、checkbox、`.ctx-item` 等无统一键盘焦点反馈。
  - **Fix**：加全局 `:focus-visible` 焦点环（2px accent + 2px offset），覆盖所有可交互元素；与 hover 态区分（键盘焦点 ≠ 指针悬停）。

- **[Medium] 图标按钮/纯图标控件缺可访问名称**（`accessibility.md › Vision`：图标控件需有文本标签供读屏）
  - **What**：`.asset-del`、`.mk-del`、`.hud-btn`、`.vt-btn.vt-icon` 多为 SVG symbol，需确认有 `title`/`aria-label`。DOM 抽查中未普遍见到。
  - **Fix**：为每个纯图标按钮补 `aria-label`（中文动作名，如「删除此资产」），SVG 保留 `aria-hidden="true"`。属 index.html 结构微调，不改 JS。

- **[High→记录为限制] 命令不可从菜单栏到达**（`designing-for-macos.md › Best practices`：菜单可达所有命令）
  - **What**：pywebview 窗口无原生菜单栏，导出/设置/导入等只在按钮。交接文档已评估 winforms 菜单成本高。
  - **决策**：遵循用户/文档约束「不引入高成本原生菜单」，作为已知平台限制记录，不强行实现；用可见工具栏按钮 + 快捷键（若已有）补偿。

## Craft notes

- **[High] 字号/间距全 px，缺少间距网格**：`tokens.md` 建议 4/8/12/16/20/24/32 间距刻度（skill suggestion）。当前 padding/margin 散落 5/6/7/9/11px 等非网格值。重构时令牌化到 4px 基数网格，提升对齐一致性。
- **[Medium] point of view 明确**：深炭灰 + 柔和青蓝 + 等宽数据列 + 细分隔线，是专业的 Signal/SDR 工具气质，不是模板化的奶油色/霓虹色。签名元素 = 3D 地球（多图层页）+ 状态条时间序列。保留并让周边更安静。
- **[Medium] 01/02/03 面板编号**：`panel-no` 用在「观测通道/卫星」等面板，是真实的操作顺序（选源→选通道→出图），符合 `writing.md › structure`，不算无意义装饰。但需与对比度修复同步提亮（当前 tx-2 太暗）。
- **可删除的一件装饰**：`.empty-mark` 的 conic-gradient 雷达花样（空态图标）——多个空态重复出现，增加视觉噪音且属"装饰性 delight"。建议简化为单一静态符号（青蓝圆环/卫星符号），把注意力让给空态里的行动按钮。属 Low，可在抛光阶段决定。

## What works（保留）

- 五标签结构（`tab-views.md › Best practices`：5 个 < 6 上限、名词标签、同区互斥）符合规范，保留。
- 顶栏品牌 + 标签 + 操作区三段式；`--accent` 青蓝用于主按钮与激活态、一次只强调一处（SatDump/Signal 血统的正确用法），保留。
- 深炭灰背景层次（bg-deep/bg-0/bg-1/bg-2 四级）已经形成清晰的信息层级，保留并只修对比度。
- 日志 300ms 批量推送、3D 地球按需渲染、右键菜单、状态条——这些是功能与性能的正确决策，重构不触碰。
- `@media (prefers-reduced-motion: reduce)` 已存在，保留并在重写时覆盖所有新增 transition。

## Platform notes

- 这是 Web 技术栈跑在桌面 WebView2 里，不是原生 macOS App：Apple 的平台惯例（菜单栏、原生窗口 chrome）只能部分采纳，其余以 CSS/自定义实现，按 `cross-platform.md` 翻译。深色单主题是合理选择：`dark-mode.md › Best practices` 允许「immersive media / 专注内容时仅用深色」，本项目是夜间接收站工具，深色为唯一外观；不做应用内外观切换。
- 不引入 Liquid Glass / 毛玻璃：这是浮动功能层材料（`liquid-glass.md`），专业深色工具慎用，且 WebView2 里 backdrop-filter 性能/观感不可控。用户/文档明确排除。
- 键盘焦点、命中区（桌面默认 28×28pt、最小 20×20pt）、hover 反馈是本次可达性重点，均可在纯 CSS 层完成，不违反「不动业务 JS」。

## 重构序列（apple-design 规定）

1. **可达性**：tx-2 → #979da0、accent-dim 文本语义 → #6aa8ba、字号提到桌面默认、rem 化、:focus-visible 焦点环、图标 aria-label。
2. **桌面惯例**：hover/press 反馈补全、命中区 ≥20pt、reduced-motion 覆盖。
3. **工艺**：间距 4px 网格令牌化、字阶重定（层级靠字重+尺寸）、签名元素周边降噪。
4. **抛光**：简化 empty-mark、数据列等宽对齐、边界态核对。

## 验证门槛

- `scripts/contrast.mjs` 全部文字对 ≥4.5:1（含新 token）。
- 五标签源码版目检一致性；键盘 Tab 焦点环可见；放大 200% 关键层级不截断。
- 纯 app.css + index.html 结构微调，`node --check app.js` 与 `compileall` 通过，业务 JS 零改动。
