# SUPCON HMI 工具集

面向 SUPCON（中控）DCS **VisualField** 的 HMI 工程工具集。

围绕 `.pic`（画面）与 `.template`（模板）两类文件，提供解析、预览、改色、导出等能力，
纯 Python 实现，解析与渲染核心自研，不依赖任何商业库。

## 工具一览

| 工具 | 目录 | 说明 |
|---|---|---|
| **模板处理工具 LTS** | [`模板处理工具/`](模板处理工具/) | `.template` 解析预览、批量改色、一键去3D化、缩略图同步 |

> 其余工具（快速解析、PIC-Studio、Web画布、XML导出）后续陆续整理入库。

## 目录结构

```
SUPCON/
├── README.md                      本文件（工具集总览）
├── .gitignore
└── 模板处理工具/                   模板处理工具 LTS
    ├── README.md                   工具说明
    ├── 模板处理工具.exe             免安装可执行文件（Windows x64）
    ├── 模板处理工具.pyw             源码入口
    ├── 模板处理工具.spec            PyInstaller 打包配置
    ├── 使用说明.txt                 面向最终用户的操作说明
    ├── 开发日志.md                  完整迭代记录与技术决策
    ├── 产品页.html                  单文件产品落地页
    └── sdff/                       解析 / 渲染 / 预览核心
        ├── __init__.py
        ├── container.py            SDFF 容器与 TLV 属性树（可读可写）
        ├── ole2_parser.py          OLE2 复合文档解析（只读）
        ├── render.py               模板 → SVG
        ├── preview.py              SVG → tkinter Canvas 渲染
        ├── template_ops.py         字段读写 / 处理流水线
        ├── shapes.py               图元遍历与位号抽取
        └── embedded.py             内嵌光栅（缩略图）读写
```

## 快速开始

### 模板处理工具

1. 下载 [`模板处理工具/模板处理工具.exe`](模板处理工具/模板处理工具.exe)
2. 双击运行，无需安装 Python
3. 拖入或选择 `.template` 文件 → 改色 → 应用并另存

详见 [模板处理工具/README.md](模板处理工具/README.md) 与
[模板处理工具/使用说明.txt](模板处理工具/使用说明.txt)。

## 技术背景

### VisualField 文件格式

- `.pic`：画面文件，SDFF 容器（magic `SDFF`，GBK 编码）
- `.template`：模板文件，SDFF 容器，或 OLE2 复合文档（magic `D0CF11E0`）

SDFF 容器内是 zlib 压缩的流：`DocInfo` / `PageInfo` / `Image` / `Shape` / `Tag` / `Text`，
属性以 TLV 树组织。

### 四个颜色字段

| 字段 | 作用 |
|---|---|
| `backColor` | 面填充主色（Rect/Ellipse/Chord 正面）+ 管线主色 + 箭头 |
| `edgeColor` | 描边色（所有轮廓线）|
| `foreColor` | 前景色；也是渐变的两端色、管线兜底描边 |
| `fontColor` | 文字颜色 |

**渐变规则**：VF 渲染面图元时为 `foreColor(边缘) → backColor(中心) → foreColor(边缘)`。
两者相同 → 无渐变（平面）；两者不同 → 立体渐变。

「**去3D化**」就是把 `backColor` 与 `foreColor` 同设白色，消除立体感。

### 缩略图（Image 流）

`.template` 内嵌一张 128×128 的 BMP 缩略图，供 VF 的模板预览使用。

- 只改 Shape 颜色，缩略图不会变（VF 里看起来还是旧的 3D 效果）
- 删除 Image 流 → VF 里没有缩略图
- **正确做法**：按改后画面重新渲染缩略图并写回 Image 流

## 环境要求

- Windows 10/11 x64
- 使用 exe：无需环境
- 运行源码：Python 3.9+（含 tkinter）
- 缩略图重渲染：需要系统安装 Chrome 或 Edge（用于 SVG 光栅化）

## 许可

内部工程工具，未公开授权。
