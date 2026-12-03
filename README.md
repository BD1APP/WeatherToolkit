# WeatherToolkit — 多卫星解码工作台

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0.html)
![Platform](https://img.shields.io/badge/platform-Windows%2010/11%20x64-lightgrey)
![Release](https://img.shields.io/badge/release-v3.0.0-7ec8e3)

WeatherToolkit 是一个 Windows 桌面工作台，用于解码 **FY-4 AGRI L1 圆盘（NOM/FDI）HDF**、**FY-3 MERSI L1 轨道 HDF**、**FY-2 S-VISSR 展宽二进制 / NOM HDF** 与 **GK-2A LRIT 已解码图像**。v3 采用 SatDump 风格标签化界面：四个标签页覆盖从直观浏览到多星叠加的完整工作流。

数据来源为 [国家卫星气象中心（NSMC）数据服务网](https://data.nsmc.org.cn/)——注册实名账号即可免费下载 FY-2/FY-3/FY-4 各级数据；FY-2 S-VISSR 亦支持自接收的解调数据流。

## 截图

| 真彩色合成 | 红外伪彩 + 色标条 + 云检测 + 地理叠加 |
|---|---|
| ![真彩色](docs/screenshots/truecolor.png) | ![全功能](docs/screenshots/ir_full_features.png) |

## 功能特性（v3.0 标签化工作台）

顶部标签栏全局常驻，右上角小型「导出 / 设置 / 日志」按钮随标签页智能分派：

- **可视化数据** — 手机天气 App 式直观浏览：预览占满整页，右侧竖直工具栏一键切换 **云图（黑白红外窗区）／温度图（红蓝温标）／水汽图（蓝白增强）／真彩色**，色表按各卫星通道波长自适应
- **单帧绘制** — 经典工作流：数据源 / 观测通道（按应用场景分组）／合成产品 / 叠加要素四面板；**勾选即静默自动刷新预览**（无读条），「一键出图」移至左栏底部；缩放/平移边界钳制
- **多帧连续** — 同一卫星多个时次文件（对话框多选、按时间排序）→ **GIF 动图**导出；帧延迟可调，逐帧渲染实时预览动画
- **多图层叠加** — 视频剪辑软件式素材区（Windows 资源管理器列表、右键切换通道）+ **全球等经纬拉平地图**：静止卫星圆盘自动展平为底图，极轨 granule 按导航经纬度贴为瓦片；**静止卫星单选约束、极轨无上限**，图层按观测时间新→旧自动排序，海岸线/国界/经纬网默认叠加，选中数据自动聚焦
- **多卫星数据源**（经真实样例数据验证）：
  - **FY-4A/4B AGRI L1 NOM/FDI**（15/14 通道，波长表自适应；GEO 纯导航产品自动识别并提示）
  - **FY-3C/D/E/H MERSI L1**（自省式解析 1KM/250M/GRAN 产品，辐射值经 Planck 反演转亮温，真彩合成波长自适应，逐像素经纬度配准叠加）
  - **FY-2H NOM HDF 标称投影产品**（VIS/IR1~IR4 + VIS 1.25km 全分辨率，CAL 查表定标）
  - **FY-2 S-VISSR 展宽数据**（解扰有效信息流）与 **CSV 压缩归档**（41260B 定长记录，跨行收集子交换定标组）
  - **GK-2A LRIT 已解码图像**（SatDump 风格接收产物：PGM + product.cbor 定标/geos 投影，通道波长自文件名/波数推断）
- **10 米地理叠加**：Natural Earth 10m 海岸线（亮黄）+ 国界（暗黄）+ 10° 经纬网；FY-4 为 GEO 视线角正向公式（配准误差 1~2 像素）
- **位置标点**：内置 794 个城市库（Natural Earth populated places，中国全部 + 全球百万级人口）、IP 定位本机、手动经纬度；持久化保存
- **渲染上下文缓存**：叠加要素组合级缓存，勾选后秒级刷新；输出设置模态框持久化（`fy4_settings.json`）
- **单文件免安装**：exe 自带全部地理数据与城市库，离线可用（IP 定位除外）

## 快速开始

### 方式一：直接运行（推荐）

下载 Release 中的 `fy_app.exe`，双击即用：

> 单文件 exe 首次启动需解压到临时目录（杀软扫描可能进一步拖慢），属正常现象；再次启动会明显加快。

1. **可视化数据**标签：点「导入数据」→ 右侧工具栏切换 云图/温度/水汽/真彩色
2. **单帧绘制**标签：选文件 → 点通道行渲染 → 勾选叠加要素自动刷新 → 左下角「一键出图」
3. **多帧连续**标签：多选同时次文件 → 选通道与帧延迟 → 「生成 GIF」
4. **多图层叠加**标签：「+导入」多个数据 → 勾选即拉平贴图（右键可换通道）→ 右上「导出」合成 PNG

| 设置中的保存位置 | 输出目录留空时的默认保存位置 |
|---|---|
| 系统图片文件夹 | `<图片>\FY4\<卫星>\<日期_时次>` |
| 系统下载文件夹 | `<下载文件夹>\<卫星>\<日期_时次>` |
| 自定义目录 | `<所选目录>\<卫星>\<日期_时次>` |

出图根目录也可用环境变量 `FY4_OUT_ROOT` 自定义。

### 方式二：从源码运行

```bash
pip install -r requirements.txt
python src/fy_app.py
```

### 方式三：自行打包单文件 exe

```bash
build_exe.bat        # 需先安装: pip install pyinstaller
```

## 卫星与数据格式

### FY-4 AGRI 15 通道速查（FY-4B）

| 通道 | 波长 | 分辨率 | 用途 |
|---|---|---|---|
| CH_01 | 0.47μm | 1km | 小粒子气溶胶，真彩色 |
| CH_02 | 0.65μm | 0.5km | 植被，导航配准（星上最锐） |
| CH_03 | 0.825μm | 1km | 植被，真彩色伪绿 |
| CH_04 | 1.379μm | 2km | 卷云专用 |
| CH_05 | 1.61μm | 2km | 低云/雪识别，水云/冰云判识 |
| CH_06 | 2.25μm | 2km | 卷云、气溶胶、粒子大小 |
| CH_07 | 3.75μm(高) | 2km | 高反照率目标，火点 |
| CH_08 | 3.75μm(低) | 4km | 低反照率目标，地表 |
| CH_09 | 6.25μm | 4km | 高层水汽 |
| CH_10 | 6.95μm | 4km | 中层水汽 |
| CH_11 | 7.42μm | 4km | 低层水汽 |
| CH_12 | 8.55μm | 4km | 云 |
| CH_13 | 10.80μm | 4km | 云、地表温度（看图首选） |
| CH_14 | 12.00μm | 4km | 云、总水汽量，地表温度 |
| CH_15 | 13.3μm | 4km | 云、水汽（CO₂ 吸收段） |

### FY-2 VISSR 5 通道（02 批 S-VISSR2.0）

| 通道 | 波段(μm) | 分辨率 | 用途 |
|---|---|---|---|
| VIS | 0.55~0.90 | 1.25km | 白天的云、雪、水体 |
| IR1 | 10.3~11.3 | 5km | 昼夜云、下垫面温度（伪彩热度图首选） |
| IR2 | 11.5~12.5 | 5km | 昼夜云（分裂窗） |
| IR3 | 6.3~7.6 | 5km | 中高层水汽、半透明卷云顶温 |
| IR4 | 3.5~4.0 | 5km | 火点、高温目标 |

S-VISSR 解码支持解调/解扰后的有效信息流（每线 44356 字节）；含同步码的原始加扰流暂不支持。归档压缩格式（CSV）待真实样例校准。

### FY-3 MERSI L1

自省式解析：按 `band_name` 属性枚举全部 `EV_` 数据集（1KM 聚合产品与 250M 独立波段数据集均支持），中心波长取自文件属性 `Effect_Center_WaveLength`；发射波段辐射值经 Planck 反演转亮温（含 `TBB_Trans_Coefficient_A/B` 修正）。几何配准使用文件内（或伴随 GEO 文件）`Latitude/Longitude` 每 5 像元格网，叠加定位误差约 5~15 像元。

## 数据格式说明

### FY-4 AGRI L1 圆盘 NOM HDF

- 图像数据：`Data/NOMChannel01~15`（DN，12bit，65535 为填充值）
- 定标查找表：`Calibration/CALChannel01~15`（查表转辐亮度/亮温/反照率）
- 几何导航：`Navigation` 组（卫星高度、采样角、星下点经度）用于 GEO 视线角投影

### FY-3 MERSI L1

- `EV_250_Aggr.1KM_RefSB[4]`（波段 1~4）/ `EV_1KM_RefSB[15]`（5~19）/ `EV_1KM_Emissive[4]`（20~23）/ `EV_250_Aggr.1KM_Emissive[2]`（24~25）
- 定标：数据集属性 `Slope/Intercept`；填充值 65535 / 65533

### FY-2 S-VISSR2.0

- 每线有效信息 12 段：文件段 + IR1~IR3 高 8 位 + VIS1~VIS4（6bit）+ IR1~IR3 低 2 位 + IR4（10bit）
- 文件段内含线时间 BCD、常数块（星下点经度/卫星高度/采样角/星下点行列号）与定标块

## 数据来源与致谢

- **数据产品**：国家卫星气象中心（NSMC）风云卫星数据服务网
- **格式文档**：NSMC《风云二号（02）批静止气象卫星数据格式》《FY-3D 中分辨率光谱成像仪 L1 数据》
- **地理数据**：[Natural Earth](https://www.naturalearthdata.com/)（公有领域），10m shapefile 资源线索来自 [SatDump](https://satdump.org/) 项目的资源目录
- **城市库**：Natural Earth populated places（中国全部城市 + 全球 pop_max≥100 万）
- **思路参考**：NADIR Station（AGPL-3.0）、SatDump 等开源卫星工具链

## 开发指南

```
WeatherToolkit/
├── src/
│   ├── fy_app.py         # GUI 主入口: pywebview 窗口 + js_api 桥（模式/图层/GIF API + ctx 缓存 + 事件推送）
│   ├── ui/               # Web 前端: index.html + app.css + app.js（四标签页 + 通用视口工厂）
│   ├── sat_registry.py   # 数据源识别 + 通道目录 + 场景分组 + 可视化模式表（GEO/LEO 分类）
│   ├── fy4_decode.py     # FY-4 核心: HDF 读取/定标/渲染/投影/地理叠加/标点（CLI + 模块双用）
│   ├── fy2_svisr.py      # FY-2 S-VISSR2.0 解码（位级解复用/定标/自旋扫描投影）
│   ├── fy3_mersi.py      # FY-3 MERSI L1 自省解析/亮温反演/刈幅最近邻配准 + HRPT 解析层
│   ├── gk2a_ingest.py    # GK-2A LRIT 读取（PGM + cbor 定标/geos 投影）
│   ├── map_composite.py  # 多图层叠加: 全球等经纬拉平投影（GEO 展平/FY3 瓦片/海岸线层/合成导出）
│   ├── gif_build.py      # 多帧连续: GIF 编码（PIL 调色板量化）
│   ├── colormaps.py      # 可视化模式色表（蓝白水汽/红蓝温度）
│   └── fy4_cities.py     # 城市库常量（由 Natural Earth 数据自动生成，勿手改）
├── data/                 # Natural Earth 地理数据（打包时 --add-data 嵌入 exe）
├── docs/screenshots/     # README 用图
├── build_exe.bat         # 一键打包 fy_app.exe
└── requirements.txt
```

- **CLI 用法**（FY-4）: `python src/fy4_decode.py <HDF> [list|通道号|all|tc] [outdir] [map color bar cloud mark]`
- **渲染约定**：四类解码器统一 `prepare_context() → render_image(path, spec, ctx, do_color, do_bar) → (img, meta)` 形态，`fd.save_rendered()` 落盘，`fd.image_bytes(img, max_px)` 出预览
- **拉平投影**：GEO 经正向投影公式反查全球网格采样展平（经度按星下点卷绕）；FY-3 由每 5 像元导航格网双线性插值后散点涂写；输出 RGBA 层 + 经纬包围盒，前端按包围盒绝对定位
- **标点持久化**：exe 同目录 / src 目录下的 `fy4_markers.json`；输出偏好存于 `fy4_settings.json`
- **叠加顺序硬约束**：像素级叠加（云→地理→标点）必须在 `add_colorbar()` 之前，否则色标条扩幅后 mask 尺寸不匹配
- **进度事件**：后台线程经 `window.evaluate_js("App.onEvent(...)")` 推送 `log/progress/render_state/export_done/gif_frame/gif_done` 事件

### 待真实样例校准

- FY-2 归档 CSV 部分产品的定标块为零填充（自动检测后回退线性近似亮温，日志明示）；定标块含有效查表时自动跨行收集拼装
- FY-3 HRPT 图像重组（帧统计解析层已实现，待样例验证）

### TODO（欢迎 PR）

- [ ] GK-2A 等 .cadu 原始传输流解码（CADU→VCDU→xRIT→图像全链路，LRIT/HRIT 受 KMA 密钥加密）
- [ ] FY-3 HRPT 图像重组（待真实样例验证）
- [ ] 图层手动拖拽排序、图层透明度调节
- [ ] 通道差值产品（CH_13−CH_14 水汽修正、CH_07 火点增强）
- [ ] 多语言 README

## 许可证

本项目以 [GPL-3.0](LICENSE) 发布。使用的 Natural Earth 地理数据为公有领域。

## 免责声明

本项目仅用于卫星气象科普、科研学习与业余无线电接收场景，不构成任何气象服务承诺。数据版权归数据发布方（中国气象局/国家卫星气象中心）所有，公开传播图像请遵守其数据使用政策并注明来源。
