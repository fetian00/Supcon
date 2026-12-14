# 模板处理工具 · 原版

> VisualField `.template` 模板文件的解析、预览与批量改造工具
> **核心实现：自研 `sdff` 库直接读写二进制**

[![Version](https://img.shields.io/badge/version-LTS-brightgreen)]()
[![Build](https://img.shields.io/badge/build-PyInstaller%20onefile-blue)]()
[![Deps](https://img.shields.io/badge/runtime%20deps-zero-success)]()

---

## 与「接口版」的区别

本仓库有两个平行版本，功能相同、实现方式不同：

| | **原版（本目录）** | 接口版 |
|---|---|---|
| 核心读写 | **自研 `sdff`** 直接改二进制 | 官方 `SDFF2XMLD.exe` 转 XML 后改字段 |
| 外部依赖 | 无 | 需官方 exe（且只能在原目录运行）|
| 自包含性 | ✅ 完全自包含 | ⚠️ 需 `SDFF2XML_HOME` 指向工具目录 |
| 入口 | `模板处理工具.pyw` / `.exe` | `模板处理工具_接口版.pyw` |

**推荐**：日常使用选本版（原版）—— 无外部依赖，拷贝即用，最稳。

---

## 概述

VisualField 的 `.template` 模板文件采用私有二进制容器，长期只能通过组态软件查看与
修改。当需要**批量统一视觉风格**（例如将立体拟物化的模板改造成扁平化风格）时，
手工逐个处理成本极高且易出错。

本工具建立 `.template` 的完整解析模型，并提供可视化预览与批量改造流水线，
使这类重复性工作转为一次性配置操作。

**核心能力**：

- 双容器格式支持（SDFF 原生容器 / OLE2 复合文档）
- 应用内即时预览，不依赖浏览器
- 四个有效颜色字段的精确改写
- 一键去3D化：从数据源头消除渐变
- 缩略图同步：保证 VisualField 中的预览与改后画面一致
- 批量框选处理，源文件永不覆盖

---

## 功能特性

### 解析与预览

点击文件列表即在应用内渲染，自动缩放适配窗口。渲染链路为
`Document → SVG → tkinter Canvas`，纯 Python 实现，无需浏览器或图形库。

支持的图元：`Rect` / `Ellipse` / `RoundRect` / `Polygon` / `Polyline` / `Chord` /
`Line` / `Text` / `Group`，含线性渐变、GDI 网纹填充、贝塞尔与椭圆弧路径。

### 颜色字段改写

VisualField 中真正生效的颜色属性只有四个：

| 字段 | 作用域 |
|---|---|
| `backColor` | 面填充主色、管线主色、箭头填充 |
| `edgeColor` | 轮廓描边色 |
| `foreColor` | 前景色、渐变端点色、管线兜底描边 |
| `fontColor` | 文字颜色 |

> `fillColor` 与 `gradientEdgeColor` 经全库实证为无效字段，不提供修改入口。

### 去3D化

VisualField 渲染面图元时按以下规则生成渐变：

```
foreColor (边缘)  →  backColor (中心)  →  foreColor (边缘)
```

两端色不同时呈现立体高光效果。**去3D化**即令 `backColor == foreColor`，
使渐变退化消失，画面转为平面风格。本工具默认双字段同设 `#ffffff`。

### 缩略图同步

`.template` 的 `Image` 流内嵌一张 **128×128 / 32bpp** BMP，供 VisualField
模板库预览使用。该缩略图与 `Shape` 流相互独立：

| 操作 | VisualField 中的预览 |
|---|---|
| 仅修改颜色 | ❌ 仍显示旧的 3D 效果 |
| 删除 `Image` 流 | ❌ 完全没有缩略图 |
| **重写 BMP 像素** | ✅ 更新为改后画面 |

因此正确做法是**按改后画面重新渲染缩略图并原地写回**。处理流程：

1. 以改色后的文档渲染 SVG（`show_embedded=False`，避免画出内嵌位图占位框）
2. 剥离页面灰底矩形
3. 白色填充替换为极浅灰 `#ebebeb` —— 否则去3D化后的白色图元在白底上不可见
4. 按图元包围盒等比缩放、居中、保留 6% 边距
5. 描边按缩放比补偿加粗 —— 否则 1 世界单位的描边在 128px 下不足 1 设备像素，
   会被抗锯齿稀释至不可见
6. 无头 Chrome / Edge 以 4× 超采样渲染 → LANCZOS 降采样至 128×128 → 白底合成 → BMP 写回

依赖 Pillow 与 Chrome/Edge；缺失时自动降级为「像素拍平」近似方案。

### 批量处理

文件列表支持按住左键拖动框选（跨行触发），右键菜单提供：

- 批量去3D化
- 按当前字段批量修改（复用右侧字段表的勾选与色值）
- 打开输出文件夹

结果统一输出，源文件永不覆盖。

### 导出 XML（原始结构）

右侧栏最下方「导出为 XML」按钮，把选中模板导出为 **SDFF 原始结构 XML**。

输出的 XML 按流分段，完整保留原始字段：

```
<SDFF uuid="..." time="...">
  <Section name="DocInfo">  文档信息（版本 / 类型 / 模板名）
  <Section name="PageInfo"> 页面配置（画布尺寸 / 颜色 / 图层名）
  <Section name="Image">    内嵌缩略图（部分模板有）
  <Section name="Shape">    图元（lstShape，含全部 57~94 个原始字段）
  <Section name="Tag">      数据点绑定
  <Section name="Text">     文本内容
```

每个字段带 `type` 码：`2`=字符串 `8`=布尔 `16`=整数 `5`=字节块 `4`=数组 `3`=嵌套对象。

**实现方式**：内置 `sdfx` 包（纯标准库，65 KB），逐字节复刻原厂
`SDFF2XMLD.exe` + `SDFFD.dll`，已在 275 个真实文件上与官方输出验证一致。

| 对比项 | 原厂 SDFF2XMLD.exe | 本项目 sdfx |
|---|---|---|
| 体积 | 4.8 MB（4 个 debug DLL）| **65 KB（纯 Python）** |
| 单文件耗时 | 12 s+（多数文件挂起）| **3~35 ms** |
| OLE2 容器 | ❌ 不支持 | ✅ 支持 |
| 依赖 | MSVC 调试运行时 | 无 |

输出位置：`输出目录/XML/<模板名>.xml`

> XML 用于**原始结构保真**（字段级对照、逆向分析、写回参考）。
> 若需要语义化的图元视图（位号 / 文本 / 就近标签），请另用 JSON 导出。

---

## 使用方式

### 可执行文件（推荐）

下载 [`模板处理工具.exe`](模板处理工具.exe)，双击运行，无需安装 Python。

> **部署注意**：exe 构建时配置 `runtime_tmpdir='.'`，启动时会在**自身所在目录**
> 创建临时解压目录。请放置于可写路径（桌面 / 文档 / U 盘），
> 避免放入 `C:\Program Files\` 等受保护目录。
> 如遇权限拦截，可右键「以管理员身份运行」，或将程序加入杀毒软件白名单。

### 源码运行

```bash
python 模板处理工具.pyw
```

依赖 Python 3.9+（官方安装包自带 tkinter）。

### 作为库调用

`sdff` 包可独立使用，不依赖 GUI：

```python
from sdff import load
from sdff.render import to_svg
from sdff.template_ops import process_template

# 解析 + 渲染
doc = load("X.template")
svg = to_svg(doc)

# 改色 + 缩略图同步 + 另存
output, stats, count = process_template(
    "X.template",
    "./output",
    {"backColor": "#ffffff", "foreColor": "#ffffff"},
    raster_action="render",
)
```

---

## 输出目录

「应用并另存」的输出目录可在界面底部指定，默认为 `output/template_processed/`。

右键批量操作的输出目录优先级：

1. `桌面/模板处理结果/`
2. `程序目录/output/batch/`
3. `系统临时目录/模板处理结果/`

每个候选路径都会**实际写入探针文件**验证可用性，不可写时自动降级并在日志中提示。

---

## 构建

```bash
pip install pyinstaller
python -m PyInstaller --noconfirm 模板处理工具.spec
```

产物为 `dist/模板处理工具.exe`，单文件、免环境、可直接分发。

---

## 项目结构

| 路径 | 行数 | 职责 |
|---|---:|---|
| `模板处理工具.pyw` | 980 | GUI 入口 · 界面布局 · 交互编排 |
| `sdff/__init__.py` | 48 | 包入口 · `Document` 模型 · 加载分发 |
| `sdff/container.py` | 513 | SDFF 容器编解码 · TLV 属性树 · 原地修改 |
| `sdff/ole2_parser.py` | 345 | OLE2 复合文档解析 |
| `sdff/render.py` | 1388 | 文档模型 → SVG |
| `sdff/preview.py` | 761 | SVG → tkinter Canvas 渲染 |
| `sdff/template_ops.py` | 303 | 字段操作 · 处理流水线 |
| `sdff/shapes.py` | 174 | 图元遍历 · 属性抽取 |
| `sdff/embedded.py` | 437 | 内嵌光栅 · 提取 / 重渲染 / 写回 |
| `sdfx/` | ~1,800 | 原始结构导出（XML/JSON）· 纯标准库 · 65 KB |
| **合计** | **~6,750** | 核心代码 |

> `sdfx/` 为独立的 SDFF 解析与导出包（复刻原厂 SDFF2XMLD），
> 仅「导出 XML」功能使用，与 `sdff/` 互不依赖。

配套文档：`使用说明.txt`（最终用户）、`开发日志.md`（工程记录）、
`产品页.html`（产品介绍）。

---

## 已知限制

| 限制 | 说明 | 影响 |
|---|---|---|
| `lstFill` 多段色阶 | 模板定义了 ≥2 段渐变时 `backColor` 不生效 | 此类模板需先处理色阶，暂未支持 |
| OLE2 只读 | OLE2 容器仅支持解析与预览 | 无法写回，避免损坏文件 |
| 缩略图依赖浏览器 | 重渲染需要 Chrome / Edge | 缺失时降级为像素拍平 |
| `fillColor` 无效 | 经全库实证该字段不参与渲染 | 不提供修改入口 |
| XML 仅导出 | 导出的 XML 不能反向导回 `.template` | 用于对照分析，非往返格式 |

---

## 相关文档

- [开发日志.md](开发日志.md) — 完整迭代记录、架构决策与踩坑复盘
- [使用说明.txt](使用说明.txt) — 面向最终用户的操作步骤
- [上级 README](../README.md) — 工具集总览与格式逆向成果
