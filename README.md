# WeatherToolkit — 风云四号 AGRI 圆盘数据解码器

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0.html)
![Platform](https://img.shields.io/badge/platform-Windows%2010/11%20x64-lightgrey)

WeatherToolkit 是一个 Windows 桌面工具，用于解码 **FY-4A / FY-4B 静止气象卫星 AGRI L1 圆盘（NOM）HDF 数据**：15 个通道渲染、真彩色合成、红外伪彩温标、温度色标条、云层检测、10 米精度地理叠加、位置标点，一条龙出图。

数据来源为 [国家卫星气象中心（NSMC）数据服务网](https://data.nsmc.org.cn/)——注册实名账号即可免费下载 FY-2/FY-3/FY-4 各级数据。

## 截图

| 真彩色合成 | 红外伪彩 + 色标条 + 云检测 + 地理叠加 |
|---|---|
| ![真彩色](docs/screenshots/truecolor.png) | ![全功能](docs/screenshots/ir_full_features.png) |

## 功能特性

- **15 通道渲染**：AGRI 全部波段，GUI 下拉选择或一键渲染全部，通道标签带官方中心波长（`CH_13[10.8um]` 格式）
- **真彩色合成**：CH_01（蓝）+ CH_02（红）+ CH_03（伪绿 0.5×(C01+C03)），无需绿光通道
- **红外伪彩温标**：亮温 190~330K 五段配色，白=深对流云顶，黑=暖地表
- **温度色标条**：伪彩图右侧拼接色带 + K/°C 双刻度
- **云层检测**：CH_13 单通道阈值（BT<270K）；伪彩/真彩模式画白色轮廓描边，灰度图半透明涂白。注：夜间低云/雾检测能力有限
- **10 米地理叠加**：Natural Earth 10m 海岸线（亮黄）+ 国界（暗黄）+ 10° 经纬网 + 赤道/中央经线；投影为 GEO 视线角正向公式，配准误差 1~2 像素
- **位置标点**：内置 794 个城市库（Natural Earth populated places，中国全部 + 全球百万级人口）、IP 定位本机、手动经纬度；自定义名称与颜色，持久化保存，投影绘制在图上
- **自动分目录**：按卫星 + 观测时次自动归档（`<出图根>\<FY-4B>\<20261129_0200>\`）
- **单文件免安装**：exe 自带全部地理数据与城市库，离线可用（IP 定位除外）

## 快速开始

### 方式一：直接运行（推荐）

下载 Release 中的 `fy4_gui.exe`（标准版）或 `fy4_gui_dl.exe`（下载版），双击即用：

1. 选择 NSMC 下载的 AGRI L1 HDF 文件
2. 点「读取通道列表」
3. 勾选叠加选项，选通道渲染 / 全部渲染 / 真彩色合成

| 版本 | 输出目录留空时的默认保存位置 |
|---|---|
| `fy4_gui.exe` | `<图片>\FY4\<卫星>\<日期_时次>` |
| `fy4_gui_dl.exe` | `<下载文件夹>\<卫星>\<日期_时次>` |

出图根目录可用环境变量 `FY4_OUT_ROOT` 自定义。

### 方式二：从源码运行

```bash
pip install -r requirements.txt
python src/fy4_gui.py
```

### 方式三：自行打包单文件 exe

```bash
build_exe.bat        # 需先安装: pip install pyinstaller
```

## AGRI 15 通道速查（FY-4B）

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

## 数据格式说明

解码针对 NSMC 的 FY-4 AGRI L1 圆盘产品 HDF5 布局：

- 图像数据：`Data/NOMChannel01~15`（DN，12bit，65535 为填充值）
- 定标查找表：`Calibration/CALChannel01~15`（查表转辐亮度/亮温/反照率）
- 几何导航：`Navigation` 组（卫星高度、采样角、星下点经度）用于 GEO 视线角投影

## 数据来源与致谢

- **数据产品**：国家卫星气象中心（NSMC）风云卫星数据服务网
- **地理数据**：[Natural Earth](https://www.naturalearthdata.com/)（公有领域），10m shapefile 资源线索来自 [SatDump](https://satdump.org/) 项目的资源目录
- **城市库**：Natural Earth populated places（中国全部城市 + 全球 pop_max≥100 万）
- **思路参考**：NADIR Station（AGPL-3.0）、SatDump 等开源卫星工具链

## 开发指南

```
WeatherToolkit/
├── src/
│   ├── fy4_decode.py     # 核心：HDF 读取/定标/渲染/投影/地理叠加/标点（CLI + 模块双用）
│   ├── fy4_gui.py        # 标准版 GUI（tkinter，输出默认 图片\FY4）
│   ├── fy4_gui_dl.py     # 下载版 GUI（输出默认 系统下载文件夹）
│   └── fy4_cities.py     # 城市库常量（由 Natural Earth 数据自动生成，勿手改）
├── data/                 # Natural Earth 地理数据（打包时 --add-data 嵌入 exe）
├── docs/screenshots/     # README 用图
├── build_exe.bat         # 一键打包两个 exe
└── requirements.txt
```

- **CLI 用法**：`python src/fy4_decode.py <HDF> [list|通道号|all|tc] [outdir] [map color bar cloud mark]`
- **标点持久化**：exe 同目录 / src 目录下的 `fy4_markers.json`
- **关键函数**：`process()`（渲染主流程，CLI/GUI 共用）、`geo_to_px()`（GEO 投影正向公式）、`load_shp_polylines()`（无依赖 SHP 解析器，支持 Polyline/Polygon）
- **叠加顺序**：像素级叠加（云→地理→标点）必须在 `add_colorbar()` 之前，否则色标条扩幅后 mask 尺寸不匹配

### TODO（欢迎 PR）

- [ ] 支持 FY-4A（14 通道）波长表与产品名自适应
- [ ] 更多投影输出（等经纬/墨卡托裁剪重投影）
- [ ] 通道差值产品（CH_13−CH_14 水汽修正、CH_07 火点增强）
- [ ] 配置文件持久化输出目录偏好
- [ ] 多语言 README

## 许可证

本项目以 [GPL-3.0](LICENSE) 发布。使用的 Natural Earth 地理数据为公有领域。

## 免责声明

本项目仅用于卫星气象科普、科研学习与业余无线电接收场景，不构成任何气象服务承诺。数据版权归数据发布方（中国气象局/国家卫星气象中心）所有，公开传播图像请遵守其数据使用政策并注明来源。
