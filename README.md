# 模板处理工具 · 原版

> VisualField `.template` 模板的解析、预览与批量改造工具
> **核心实现：自研 `sdff` 库直接读写二进制，零第三方依赖**

[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0078D4)]()
[![Python](https://img.shields.io/badge/python-3.9%2B-3776AB)]()
[![Deps](https://img.shields.io/badge/runtime%20deps-zero-success)]()
[![License](https://img.shields.io/badge/license-Internal-lightgrey)]()

SUPCON（中控）DCS **VisualField** 的 `.template` 模板是私有二进制容器，长期只能靠组态软件
逐张改。本工具建立完整解析模型，把"批量统一视觉风格"（如立体拟物 → 扁平）从手工劳动
变成一次性配置。

同系列工具（快速解析、线段修改、位号规范、PIC 画板）在 `02_工具\` 同级目录，各有独立仓库。

---

## 目录

- [快速开始](#快速开始)
- [功能特性](#功能特性)
- [输出目录](#输出目录)
- [目录结构](#目录结构)
- [构建](#构建)
- [作为库调用](#作为库调用)
- [格式逆向成果](#格式逆向成果)
- [已知限制](#已知限制)
- [工程规范](#工程规范)

---

## 快速开始

### 可执行文件

双击 [`模板处理工具.exe`](模板处理工具.exe)，无需 Python。

> exe 打包时配置了 `runtime_tmpdir='.'`，启动会在**自身所在目录**解出临时目录。
> 请放在可写路径（桌面 / 文档 / U 盘），别放 `C:\Program Files\`。
> 杀软误报时加白名单即可。

### 源码

双击 [`启动.bat`](启动.bat)，或：

```bash
cd src
py -3 模板处理工具.pyw
```

`启动.bat` 会先校验 `py -3` 和 tkinter，缺环境时给中文提示而不是闪退。

### 三步上手

1. 添加 `.template` 文件（可多选，列表支持左键拖动框选）
2. 点文件看预览，右侧调四个颜色字段
3. 「应用并另存」或右键批量「去3D化 / 按当前字段修改」

源文件永不覆盖。

---

## 功能特性

### 解析与预览

点击文件即在应用内渲染，渲染链路 `Document → SVG → tkinter Canvas`，纯 Python，
不依赖浏览器。支持 `Rect` / `Ellipse` / `RoundRect` / `Polygon` / `Polyline` / `Chord` /
`Line` / `Text` / `Group`，含线性渐变、GDI 网纹填充、贝塞尔与椭圆弧。

### 颜色字段

VisualField 真正生效的颜色属性只有四个：

| 字段 | 作用域 |
|---|---|
| `backColor` | 面填充主色、管线主色、箭头填充 |
| `edgeColor` | 轮廓描边色 |
| `foreColor` | 前景色、渐变端点色、管线兜底描边 |
| `fontColor` | 文字颜色 |

> `fillColor` 与 `gradientEdgeColor` 经全库实证不参与渲染，不提供修改入口。

### 去3D化

面图元的渐变规则：

```
foreColor (边缘)  →  backColor (中心)  →  foreColor (边缘)
```

两端色相同时无渐变、呈平面。**去3D化**即令 `backColor == foreColor`，本工具默认双设 `#ffffff`。

### 缩略图同步

`.template` 的 `Image` 流内嵌一张 **128×128 / 32bpp** BMP，供 VF 模板库预览，与 `Shape`
流完全独立——只改颜色，VF 里还是旧的 3D 样子；删掉 `Image` 流，则完全没有缩略图。
唯一正确做法是**按改后画面重渲染并原地写回 BMP**：

1. 以改色后的文档渲染 SVG（`show_embedded=False`，不画内嵌位图占位框）
2. 剥离页面灰底矩形
3. 白色填充替换为 `#ebebeb`——否则去3D化后的白色图元在白底上不可见
4. 按包围盒等比缩放、居中、留 6% 边距
5. 描边按缩放比补偿加粗——否则 1 世界单位在 128px 下不足 1 像素，被抗锯齿抹掉
6. 无头 Chrome/Edge 4× 超采样 → LANCZOS 降到 128×128 → 白底合成 → BMP 写回

依赖 Pillow 与 Chrome/Edge，缺失时自动降级为「像素拍平」近似。

### 批量处理

右键菜单：批量去3D化 / 按当前字段批量修改（复用右侧勾选与色值）/ 打开输出文件夹。
支持跨行拖动框选。

### 导出 XML（原始结构）

右侧栏底部「导出为 XML」，把选中模板导成 SDFF 原始结构 XML，按流分段、字段全保留：

```
<SDFF uuid="..." time="...">
  <Section name="DocInfo">  版本 / 类型 / 模板名
  <Section name="PageInfo"> 画布尺寸 / 颜色 / 图层名
  <Section name="Image">    内嵌缩略图
  <Section name="Shape">    lstShape，57~94 个原始字段
  <Section name="Tag">      数据点绑定
  <Section name="Text">     文本内容
```

字段带 `type` 码：`2`=字符串 `8`=布尔 `16`=整数 `5`=字节块 `4`=数组 `3`=嵌套对象。

由内置 `sdfx` 包实现（纯标准库，65 KB），逐字节复刻原厂 `SDFF2XMLD.exe`，已在 275 个
真实文件上与官方输出验证一致：

| 对比项 | 原厂 SDFF2XMLD.exe | 本项目 sdfx |
|---|---|---|
| 体积 | 4.8 MB（4 个 debug DLL）| **65 KB（纯 Python）** |
| 单文件耗时 | 12 s+（多数文件挂起）| **3~35 ms** |
| OLE2 容器 | ❌ | ✅ |
| 依赖 | MSVC 调试运行时 | 无 |

输出位置：`输出目录/XML/<模板名>.xml`。XML 只用于原始结构保真与对照，**不能导回**。

---

## 输出目录

「应用并另存」默认 `输出目录/template_processed/`，界面底部可改。

右键批量的输出目录按三级回退，每级都**实际写探针文件**验证，不可写则降级并记日志：

1. `桌面/模板处理结果/`
2. `程序目录/output/batch/`
3. `系统临时目录/模板处理结果/`

---

## 目录结构

```
模板处理/
├── 模板处理工具.exe         成品（10-23 打包，不含后来的 XML 导出按钮）
├── 启动.bat                 源码入口
├── README.md                本文件
├── docs/
│   ├── 开发日志.md           迭代记录、架构决策、踩坑复盘
│   ├── 使用说明.txt          面向最终用户
│   └── 产品页.html           产品介绍页
├── src/
│   ├── 模板处理工具.pyw      GUI 入口 · 界面 · 交互编排
│   ├── 模板处理工具.spec     PyInstaller 配置
│   ├── sdff/                自研解析 / 渲染核心
│   └── sdfx/                原始结构导出（XML / JSON）
├── bridge/                  C++ 逆向工作区（历史）
└── _归档_模板处理工具_接口版_20261210.zip
```

代码行数：

| 路径 | 行数 | 职责 |
|---|---:|---|
| `src/模板处理工具.pyw` | 994 | GUI 入口 · 布局 · 交互编排 |
| `src/sdff/container.py` | 430 | SDFF 容器编解码 · TLV 属性树 · 原地修改 |
| `src/sdff/render.py` | 1305 | 文档模型 → SVG |
| `src/sdff/preview.py` | 689 | SVG → tkinter Canvas |
| `src/sdff/embedded.py` | 359 | 内嵌缩略图 · 提取 / 重渲染 / 写回 |
| `src/sdff/ole2_parser.py` | 299 | OLE2 复合文档解析 |
| `src/sdff/template_ops.py` | 257 | 字段操作 · 处理流水线 |
| `src/sdff/shapes.py` | 150 | 图元遍历 · 属性抽取 |
| `src/sdff/__init__.py` | 47 | 包入口 · `Document` · 加载分发 |
| `src/sdfx/`（10 个文件） | 1518 | SDFF↔XML/JSON，复刻原厂，纯标准库 |
| **合计** | **≈ 6,048** | |

`sdff` 与 `sdfx` 互不依赖：前者改二进制，后者只读导出。

> 接口版（走官方 `SDFF2XMLD.exe`）已归档为 zip。它卡在"exe 只能在原安装目录跑"，
> 需要 `SDFF2XML_HOME` 环境变量；日常用本版就好。

---

## 构建

```bash
cd src
py -3 -m PyInstaller --noconfirm 模板处理工具.spec
```

产物 `src/dist/模板处理工具.exe`，单文件、免环境。

`--add-data` 的相对路径按 spec 所在目录解析，不在 spec 目录下打包要传绝对路径。

---

## 作为库调用

`sdff` 可独立使用，不依赖 GUI：

```python
import sys
sys.path.insert(0, "src")

from sdff import load
from sdff.render import to_svg
from sdff.template_ops import process_template

doc = load("X.template")
svg = to_svg(doc)

output, stats, thumbs = process_template(
    "X.template",
    "./output",
    {"backColor": "#ffffff", "foreColor": "#ffffff"},
    raster_action="render",   # 同步重渲染缩略图
)
```

---

## 格式逆向成果

| 格式 | 魔数 | 结构 | 读写 |
|---|---|---|---|
| **SDFF** | `SDFF` | 文件头 + 目录表 + zlib 压缩流 | 读 / 写 |
| **OLE2** | `D0CF11E0` | 复合文档（CFB） | 只读 |

SDFF 内部按命名流划分：

```
DocInfo    文档级元信息（版本、画布尺寸、GUID）
PageInfo   页面级配置（仅 .pic）
Image      模板预览缩略图（部分 .template）
Shape      图元定义（矢量几何 + 样式）
Tag        数据点绑定
Text       文本内容
```

属性是 **TLV 递归树**，`container.py` 完成编解码与原地修改。设计原则：
**未变更字段逐字节保持原值**，流顺序、压缩参数、文件头一律沿用源文件，不主动"清理"看似无用的字段。

分层：GUI → 流水线（`template_ops`）→ 容器/渲染/光栅 → 模型（`Document` / `Shape` / `Stream`）。
上层只依赖下层，核心层不感知 GUI。

---

## 已知限制

| 限制 | 说明 | 影响 |
|---|---|---|
| `lstFill` 多段色阶 | 模板定义 ≥2 段渐变时 `backColor` 不生效 | 这类模板需先处理色阶，暂未支持 |
| OLE2 只读 | 仅解析与预览 | 无法写回，避免损坏 |
| 缩略图依赖浏览器 | 重渲染需 Chrome / Edge | 缺失时降级为像素拍平 |
| `fillColor` 无效 | 不参与渲染 | 不提供入口 |
| XML 仅导出 | 不能导回 `.template` | 用于对照分析，非往返格式 |

---

## 工程规范

| 维度 | 规范 |
|---|---|
| 提交粒度 | 单一职责；功能 / 修复 / 文档分开提交 |
| 提交信息 | `类型: 摘要`，正文写动机、方案、影响范围 |
| 缺陷记录 | 五段式：现象 → 根因 → 修复 → 验证 → 教训（见开发日志） |
| 验证策略 | 渲染规则以 VF 实机输出为基准；改完做全库回归 |
| 文档同步 | 改代码同步改 README（对外契约）与开发日志（决策依据） |
| 依赖管理 | 核心零第三方依赖；可选能力必须提供降级路径 |

---

## 相关文档

- [`docs/开发日志.md`](docs/开发日志.md) — 完整迭代与架构决策
- [`docs/使用说明.txt`](docs/使用说明.txt) — 最终用户操作步骤
- [`docs/产品页.html`](docs/产品页.html) — 产品介绍

## 许可

内部工程工具，未经授权不得外传或用于商业分发。