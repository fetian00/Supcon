# SUPCON 组态工具链

面向中控（SUPCON）DCS **VisualField** 组态文件的一组桌面工具：解析、查看、生成、编辑 `.pic` 画面与 `.template` 模板。

`.pic` / `.template` 是私有二进制容器（SDFF 格式），没有公开文档，长期只能靠组态软件逐张手工修。这里的工具把格式逆向出来，用纯 Python 重建了读写链，因此批量处理、脚本化、和 AI 协作都成为可能。

## 工具一览

| 工具 | 做什么 | 入口 | 运行时依赖 |
|---|---|---|---|
| **快速解析** | 拖入工程 ZIP，勾选页面，生成可离线查看的无限画布 | `快速解析\启动.cmd` | tkinterdnd2（缺失可手动选文件） |
| **模板处理** | `.template` 的解析、预览与批量视觉改造（立体拟物 → 扁平） | `模板处理\启动.bat` | 无（纯标准库） |
| **位号规范** | 只读扫描画面位号，表格里确认切段与修正，再写回 | `位号规范\启动.bat` | tkinterdnd2 |
| **线段修改** | 只改 `Line` 图元的描边颜色与线宽，其余字段逐字节不动 | `线段修改\启动.bat` | 无 |
| **PIC 画板** | 独立桌面窗口里从零画 `.pic`，也能导入既有画面重构 | `PIC画板\启动PIC画板.pyw` | fastapi、uvicorn、pywebview、pythonnet、clr-loader |

## 环境要求

- Windows 10 / 11 x64
- Python 3.10 及以上（安装时勾选 `Add Python to PATH`）
- 除 PIC 画板外，其余工具均为纯标准库实现

PIC 画板缺依赖时双击会弹出提示框，直接给出可复制的安装命令：

```
python -m pip install fastapi uvicorn pywebview pythonnet clr-loader
```

## 快速开始

每个工具都是自包含的：顶层一个启动入口 + `README.md` + `src\` 源码目录，双击入口即可运行。各工具的详细用法、参数格式、已踩过的坑都在各自的 README 里。

```
工具\
├── 快速解析\      启动.cmd  README.md  src\
├── 模板处理\      启动.bat  README.md  src\
├── 位号规范\      启动.bat  README.md  src\
├── 线段修改\      启动.bat  README.md  src\
└── PIC画板\       启动PIC画板.pyw  README.md  core\  web\  vendor\
```

源码版和打包版行为一致：`启动.*` 只是把 `pythonw` 指向 `src\` 里的入口脚本，打包成 exe 时入口与资源路径的换算在代码里已经处理过。

## 共同技术底座

所有工具共用同一套格式实现，分成两层：

**`sdff` —— 带渲染的解析核心**

读 SDFF 容器的五个流（`DocInfo` / `PageInfo` / `Shape` / `Tag` / `Text`），提供图元树遍历、字段读写、SVG 渲染和页面属性。写回画面时用它，因为只有它带 `render`。

**`sdfx` —— 纯标准库严格解析器**

逐字节复刻原厂 `SDFF2XMLD.exe` + `SDFFD.dll`。对 275 个真实文件（186 个 `.pic` + 88 个 `.template`，含 `BGTemplate` / `UserTemplate` 子目录）与原 exe 输出做过逐行集合对拍，**275/275 一致**。用于按字段精确读取、导出 XML/JSON/SVG。

两者不能混用：`sdff.Document` 带 `page_info`，`sdfx` 的没有，混着用会 `AttributeError`。

### 格式要点

| 项 | 事实 |
|---|---|
| 容器 | 头部 `0x40`，目录项 `0x80`，第一个流偏移按 `4096` 对齐 |
| 流顺序 | `DocInfo` → `PageInfo` → `Shape` → `Tag` → `Text` |
| 颜色 | `COLORREF = 0x00BBGGRR`，**BGR 不是 RGB** |
| 容器长度 | 包含自身 4 字节，`size = 4 + len(children) + 1` |
| `Group` | 用 `left/top/right/bottom`，子图元是 `{"t":3,"n":"0","v":[...]}` |
| `Plate` / `Symbol` | 符号库引用型，只有 `posX/posY`，没有 `startX/endX` |
| `Line` | 只有 `startX/startY/endX/endY`，**没有 `arPoint`** |

## 几条设计约束

**写回永远不覆盖原文件。** 所有会修改 `.pic` 的操作都写到 `.ai_draft` 副本，包括 PIC 画板的编辑和位号规范的生成。这是工业现场的硬要求：先在 VisualField 里试打开确认，再由人决定是否替换原件。

**模板是引用，不是内嵌。** 画面里的位号面板、阀门、泵只存引用路径（如 `位号面板\模拟量1小数位.template`），图元本体在工程目录的 `HMI\UserTemplate\` 下。目标机器缺这个目录，打开就会弹「模板对象文件打开失败」。

**源文件优先于打包产物。** 仓库只收源码，`.exe` 与 `build/`、`dist/` 不进版本控制；需要分发时重新打包，或从发布页取。

## 许可

内部工具，未开源授权。格式解析成果基于对原厂程序的行为复刻，不包含原厂二进制或反编译产物。