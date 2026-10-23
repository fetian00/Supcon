# 模板处理工具 LTS

处理 SUPCON VisualField（DCS）`.template` 模板文件的 Windows 桌面工具：
解析预览、批量改色、一键去3D化、缩略图同步。

纯 Python + tkinter 实现，**零第三方依赖**；解析与渲染核心自研，同时支持 SDFF 与 OLE2 两种容器格式。

> **LTS 说明**：本版本为长期支持版，功能完整、行为稳定。
> 已修复：缩略图渐变同步、批量输出目录权限回退、`.pic`/`.template` 取色差异。

## 功能

- **解析预览**：点击文件即在应用内渲染 SVG，自动缩放适配窗口，无需浏览器
- **改色**：`backColor` / `edgeColor` / `foreColor` / `fontColor` 四个有效颜色字段
- **去3D化**：把 `backColor` 与 `foreColor` 同设白色，消除 VF 的
  `foreColor(边缘) → backColor(中心) → foreColor(边缘)` 立体渐变，画面变平面
- **缩略图同步**：改色后按新画面重渲染 `.template` 内嵌的 128×128 缩略图并写回，
  导入 VF 后模板预览与改后画面一致
- **批量处理**：文件列表按住左键拖动框选，右键批量「去3D化 / 按当前字段修改」
- **安全另存**：结果写副本，源文件永不覆盖

## 使用

### 直接运行（推荐）

下载 [`模板处理工具.exe`](模板处理工具.exe)，双击即可，无需安装 Python。

> exe 启动时会在**自身所在目录**创建临时解压目录（`runtime_tmpdir='.'`），
> 因此请放在可写的路径下（桌面、文档、U 盘均可），不要放进 `C:\Program Files\`。
> 若遇权限问题，右键「以管理员身份运行」。

### 源码运行

```bash
python 模板处理工具.pyw
```

需要 Python 3.9+（含 tkinter，官方安装包默认自带）。

## 缩略图同步（重要）

`.template` 文件里内嵌一张 128×128 的缩略图（Image 流），VF 的模板预览就用它。

只改 Shape 颜色的话，模板内容变了但缩略图还是旧的 —— 导入 VF 后看到的预览仍是原来的 3D 效果。

**解决办法**：勾选右侧「同步更新缩略图」（默认已勾选）。处理流程：

1. 用改色后的文档渲染 SVG（`show_embedded=False`，不画内嵌位图占位框）
2. 去掉页面灰底矩形
3. 白色填充换成极浅灰 `#ebebeb`（否则去3D化后的白塔身在白底上看不见）
4. 按图元包围盒等比缩放、居中、留 6% 边距
5. 描边按缩放比加粗（避免 1px 描边被抗锯齿稀释）
6. 无头 Chrome/Edge 渲染，4 倍超采样 → 缩到 128px → 白底合成 → BMP 写回 Image 流

依赖 Pillow 与 Chrome/Edge；缺失时自动降级为「像素拍平」近似方案。

> **实测结论**：直接删掉 Image 流不可行 —— VF 里会没有缩略图。
> 只改颜色也不行 —— 缩略图不变。必须重写 BMP 像素。

## 批量输出目录

右键批量操作（去3D化 / 按当前字段修改）统一输出到 `桌面\模板处理结果\`。

若该目录不可写（安全软件拦截、策略限制等），自动按以下顺序回退：

1. `桌面\模板处理结果`
2. `程序目录\output\batch`
3. `系统临时目录\模板处理结果`

每个候选都会实际写入探针文件验证，切换时在日志中提示。

## 自行打包

```bash
pip install pyinstaller
python -m PyInstaller --noconfirm 模板处理工具.spec
```

产物在 `dist\模板处理工具.exe`，单文件、免环境、可直接分发。

## 项目结构

```
模板处理工具.pyw      主程序（GUI，Notion 风格界面）
模板处理工具.spec     PyInstaller 打包配置
模板处理工具.exe      打包好的可执行文件（Windows x64）
sdff/                 解析 / 渲染 / 预览核心（纯 Python，无第三方依赖）
  container.py        SDFF 容器与 TLV 属性树（可读可写）
  ole2_parser.py      OLE2 复合文档解析（只读）
  render.py           模板 → SVG
  preview.py          SVG → tkinter Canvas 渲染
  template_ops.py     字段读写 / 处理流水线
  shapes.py           图元遍历与位号抽取
  embedded.py         内嵌光栅（缩略图）读写
使用说明.txt          面向最终用户的操作说明
开发日志.md           完整迭代记录（R1–R15）与技术决策
产品页.html           单文件产品落地页
```

## 已知限制

- 带 `lstFill` 渐变（≥2 段色阶）的模板，改 `backColor` 不生效（渐变优先）
- OLE2 格式仅支持解析与预览，不可写回（避免损坏文件）
- `fillColor` / `gradientEdgeColor` 经实测无效果，不提供修改入口
- 缩略图重渲染需要 Chrome 或 Edge

## 更多

技术细节、踩坑记录与设计决策见 [开发日志.md](开发日志.md)。
