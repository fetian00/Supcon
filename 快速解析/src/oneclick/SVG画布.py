"""把多个 SVG 打包成一个自包含 HTML 无限画布查看器。

零依赖单文件输出：SVG 以 base64 data URI 形式内联进 <img>，
拷贝到内网任何机器双击即用，无需联网、无需安装。

画布交互（对齐 tldraw / Excalidraw 习惯）：
  - 滚轮缩放（以光标位置为中心）
  - 左键拖拽平移（按住画面外空白处）
  - 中键拖拽平移
  - 空格 + 拖拽平移
  - 双击空白处适应窗口
  - 侧栏画面列表：点击定位到对应画面，悬浮预览缩略图
  - 快捷键：1 = 1:1，F = 适应窗口，R = 重置视图

用法：
    from SVG画布 import build_canvas
    html = build_canvas([("预冷系统", "path/to/a.svg"), ...], title="画面总览")
    Path("画布.html").write_text(html, encoding="utf-8")
"""

import base64
import re
from pathlib import Path

_SVG_SIZE_RE = re.compile(
    r'<svg[^>]*?\swidth="(\d+(?:\.\d+)?)"[^>]*?\sheight="(\d+(?:\.\d+)?)"',
    re.IGNORECASE)


def _read_svg_size(svg_text: str, default=(1024, 768)):
    """从 SVG 文本解析 width/height；解析不到给默认值。"""
    m = _SVG_SIZE_RE.search(svg_text[:2048])
    if m:
        try:
            return float(m.group(1)), float(m.group(2))
        except ValueError:
            pass
    return default


def _inline_svg(svg_path: Path) -> str:
    """读 SVG → base64 data URI（img 方式加载，避免多 SVG 内联时 id 冲突）。"""
    raw = svg_path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    return "data:image/svg+xml;base64," + b64


# ---------------------------------------------------------------- HTML 模板
# 画布世界：一个 #world 大层做 translate/scale，画面卡片绝对定位其中。
_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>__TITLE__</title>
<style>
  :root {
    --bg: #f5f5f7; --dot: #d8d8dc; --panel: #ffffff; --line: #e0e0e0;
    --ink: #1d1d1f; --sub: #7a7a7a; --blue: #0066cc; --blue-soft: #e8f0fb;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body { width: 100%; height: 100%; overflow: hidden;
    font-family: "Microsoft YaHei UI", "PingFang SC", system-ui, sans-serif;
    background: var(--bg); color: var(--ink); }
  /* 点阵背景（随画布平移/缩放一起动，给出无限空间感） */
  #dots { position: absolute; inset: -200px; background-image: radial-gradient(
    var(--dot) 1.2px, transparent 1.2px); background-size: 28px 28px;
    will-change: background-position, background-size; }
  #viewport { position: absolute; inset: 0; overflow: hidden; cursor: grab; }
  #viewport.panning { cursor: grabbing; }
  #world { position: absolute; left: 0; top: 0; transform-origin: 0 0;
    will-change: transform; }
  .card { position: absolute; background: var(--panel);
    border: 1px solid var(--line); border-radius: 8px;
    box-shadow: 0 2px 10px rgba(0,0,0,.06); overflow: hidden; }
  .card .cap { height: 26px; line-height: 26px; padding: 0 10px;
    font-size: 12px; color: var(--sub); white-space: nowrap;
    border-bottom: 1px solid var(--line); background: #fafafa; }
  .card img { display: block; }
  .card:hover { border-color: var(--blue); }
  /* 左侧画面列表 */
  #side { position: absolute; left: 0; top: 0; bottom: 0; width: 210px;
    background: rgba(255,255,255,.92); backdrop-filter: blur(8px);
    border-right: 1px solid var(--line); display: flex; flex-direction: column;
    transition: transform .18s ease; z-index: 10; }
  #side.hidden { transform: translateX(-210px); }
  .side-head { display: flex; align-items: center; justify-content: space-between;
    padding: 12px 12px 8px; gap: 6px; }
  .side-head h2 { font-size: 12px; font-weight: 600; color: var(--sub); }
  .side-head button { border: 1px solid var(--line); background: #fff;
    border-radius: 6px; padding: 3px 8px; font-size: 11px; cursor: pointer;
    color: var(--ink); white-space: nowrap; }
  .side-head button:hover { border-color: var(--blue); color: var(--blue); }
  .search-wrap { padding: 0 12px 8px; }
  #search { width: 100%; border: 1px solid var(--line); border-radius: 6px;
    padding: 6px 8px; font-size: 12px; outline: none; color: var(--ink);
    background: #fff; }
  #search:focus { border-color: var(--blue); }
  #list { flex: 1; overflow-y: auto; padding: 0 6px 10px; }
  /* 侧栏右边缘中部竖向「列表」标签（收起入口）*/
  #side-toggle { position: absolute; right: -15px; top: 50%; transform: translateY(-50%);
    width: 24px; padding: 12px 0; writing-mode: vertical-rl; text-align: center;
    background: var(--blue); color: #fff; border: 0; border-radius: 0 8px 8px 0;
    font-size: 12px; cursor: pointer; z-index: 12; letter-spacing: 2px; }
  /* 侧栏收起后，屏幕最左边缘的竖向「列表」标签（展开入口）*/
  #side-tab { position: absolute; left: 0; top: 50%; transform: translateY(-50%);
    width: 24px; padding: 12px 0; writing-mode: vertical-rl; text-align: center;
    background: var(--blue); color: #fff; border: 0; border-radius: 0 8px 8px 0;
    font-size: 12px; cursor: pointer; z-index: 12; letter-spacing: 2px; display: none; }
  /* 悬浮预览缩略图 */
  #preview { position: fixed; z-index: 20; pointer-events: none;
    background: #fff; border: 1px solid var(--line); border-radius: 8px;
    box-shadow: 0 4px 20px rgba(0,0,0,.18); padding: 6px; display: none; }
  #preview img { display: block; border-radius: 4px; }
  #preview .pv-name { font-size: 11px; color: var(--sub); padding: 4px 2px 0; }
  #list button { display: block; width: 100%; text-align: left;
    border: 0; background: transparent; border-radius: 6px;
    padding: 7px 9px; font-size: 12.5px; color: var(--ink); cursor: pointer; }
  #list button:hover { background: var(--blue-soft); }
  #list button.cur { background: var(--blue); color: #fff; }
  /* 顶部工具条 */
  #bar { position: absolute; right: 12px; top: 12px; z-index: 10;
    display: flex; gap: 6px; align-items: center;
    background: rgba(255,255,255,.92); backdrop-filter: blur(8px);
    border: 1px solid var(--line); border-radius: 10px; padding: 6px; }
  #bar button { border: 1px solid var(--line); background: #fff;
    border-radius: 7px; padding: 5px 10px; font-size: 12px; cursor: pointer;
    color: var(--ink); }
  #bar button:hover { border-color: var(--blue); color: var(--blue); }
  #zoom { min-width: 46px; text-align: center; font-size: 12px;
    color: var(--sub); padding: 0 4px; }
  #hint { position: absolute; left: 50%; bottom: 14px; transform: translateX(-50%);
    z-index: 10; font-size: 12px; color: var(--sub);
    background: rgba(255,255,255,.9); border: 1px solid var(--line);
    border-radius: 999px; padding: 5px 14px; white-space: nowrap; }
</style>
</head>
<body>
<div id="dots"></div>
<div id="viewport">
  <div id="world"></div>
</div>
<div id="side">
  <div class="side-head">
    <h2>画面列表（__COUNT__）</h2>
  </div>
  <div class="search-wrap"><input id="search" type="text" placeholder="搜索画面…"></div>
  <div id="list"></div>
  <button id="side-toggle" onclick="toggleSide()" title="收起列表">列表</button>
</div>
<button id="side-tab" onclick="toggleSide()" title="展开列表">列表</button>
<div id="bar">
  <button onclick="zoomBy(1.25)">＋</button>
  <span id="zoom">100%</span>
  <button onclick="zoomBy(0.8)">－</button>
  <button onclick="fitAll()">适应窗口 (F)</button>
</div>
<div id="preview"></div>
<div id="hint">滚轮缩放 · 拖拽平移 · 双击空白适应窗口 · 点击左侧列表定位画面</div>
<script>
const PAGES = __PAGES_JSON__;
const GAP = 60, CAP_H = 40;
const COLS = 3;
const world = document.getElementById('world');
const viewport = document.getElementById('viewport');
const dots = document.getElementById('dots');
const zoomEl = document.getElementById('zoom');
const listEl = document.getElementById('list');
const searchEl = document.getElementById('search');
const previewEl = document.getElementById('preview');

// ---------- 网格定位：先算每列最大宽 / 每行最大高，再累计求坐标 ----------
// 画面尺寸互不相同时（有 1920 宽的也有窄的），不能用各自宽高当列距，
// 否则列宽不齐、卡片互相重叠。必须按列/行的最大值统一步进。
const colW = [], rowH = [];
PAGES.forEach((p, i) => {
  const c = i % COLS, r = Math.floor(i / COLS);
  colW[c] = Math.max(colW[c] || 0, p.w);
  rowH[r] = Math.max(rowH[r] || 0, p.h);
});
const colX = [], rowY = [];
{
  let x = 0, y = 0;
  for (let c = 0; c < colW.length; c++) { colX[c] = x; x += colW[c] + GAP; }
  for (let r = 0; r < rowH.length; r++) { rowY[r] = y; y += rowH[r] + CAP_H + GAP; }
}

// ---------- 构建画面卡片 ----------
const cards = [];
PAGES.forEach((p, i) => {
  const col = i % COLS, row = Math.floor(i / COLS);
  const card = document.createElement('div');
  card.className = 'card';
  card.dataset.idx = i;
  card.style.left = colX[col] + 'px';
  card.style.top = rowY[row] + 'px';
  card.style.width = p.w + 'px';
  const cap = document.createElement('div');
  cap.className = 'cap';
  cap.textContent = p.name;
  const img = document.createElement('img');
  img.src = p.src;
  img.width = p.w; img.height = p.h;
  img.draggable = false;
  img.alt = p.name;
  card.appendChild(cap); card.appendChild(img);
  world.appendChild(card);
  cards.push(card);

  const btn = document.createElement('button');
  btn.textContent = p.name;
  btn.onclick = () => focusCard(i);
  btn.addEventListener('mouseenter', () => {
    previewEl.innerHTML = `<img src="${p.src}" style="max-width:230px;max-height:170px">`;
    const nm = document.createElement('div');
    nm.className = 'pv-name';
    nm.textContent = p.name;   // 页面名走文本插入，防 HTML 注入
    previewEl.appendChild(nm);
    previewEl.style.display = 'block';
  });
  btn.addEventListener('mousemove', e => {
    previewEl.style.left = (e.clientX + 16) + 'px';
    previewEl.style.top = Math.min(e.clientY - 24, window.innerHeight - 220) + 'px';
  });
  btn.addEventListener('mouseleave', () => { previewEl.style.display = 'none'; });
  listEl.appendChild(btn);
});

// ---------- 搜索过滤 ----------
searchEl.addEventListener('input', () => {
  const q = searchEl.value.trim().toLowerCase();
  document.querySelectorAll('#list button').forEach(b => {
    b.style.display = b.textContent.toLowerCase().includes(q) ? '' : 'none';
  });
});

// ---------- 视图状态 ----------
let vx = 0, vy = 0, k = 1;   // 平移 + 缩放
function apply() {
  world.style.transform = `translate(${vx}px, ${vy}px) scale(${k})`;
  // 点阵背景跟随画布，制造无限空间感
  const s = 28 * k;
  dots.style.backgroundSize = `${s}px ${s}px`;
  dots.style.backgroundPosition = `${vx % s}px ${vy % s}px`;
  zoomEl.textContent = Math.round(k * 100) + '%';
}

// ---------- 缩放（以光标为中心） ----------
function zoomAt(cx, cy, factor) {
  const nk = Math.min(8, Math.max(0.05, k * factor));
  const r = nk / k;
  vx = cx - (cx - vx) * r;
  vy = cy - (cy - vy) * r;
  k = nk;
  apply();
}
function zoomBy(f) {
  const r = viewport.getBoundingClientRect();
  zoomAt(r.width / 2, r.height / 2, f);
}
function zoomTo(nk) {
  const r = viewport.getBoundingClientRect();
  const cx = r.width / 2, cy = r.height / 2;
  const r2 = nk / k;
  vx = cx - (cx - vx) * r2;
  vy = cy - (cy - vy) * r2;
  k = nk; apply();
}
viewport.addEventListener('wheel', e => {
  e.preventDefault();
  const r = viewport.getBoundingClientRect();
  zoomAt(e.clientX - r.left, e.clientY - r.top,
         e.deltaY < 0 ? 1.12 : 1 / 1.12);
}, { passive: false });

// ---------- 平移 ----------
let panning = false, sx = 0, sy = 0, moved = 0, spaceDown = false;
addEventListener('keydown', e => {
  if (e.code === 'Space' && !e.repeat) { spaceDown = true;
    viewport.style.cursor = 'grab'; e.preventDefault(); }
  if (e.code === 'Digit1') zoomTo(1);
  if (e.code === 'KeyF') fitAll();
  if (e.code === 'KeyR') { vx = vy = 0; k = 1; apply(); }
});
addEventListener('keyup', e => {
  if (e.code === 'Space') { spaceDown = false;
    if (!panning) viewport.style.cursor = 'grab'; }
});
viewport.addEventListener('pointerdown', e => {
  if (e.target.closest('.card') && e.button === 0 && !spaceDown) return;
  panning = true; moved = 0;
  sx = e.clientX - vx; sy = e.clientY - vy;
  viewport.classList.add('panning');
  viewport.setPointerCapture(e.pointerId);
});
viewport.addEventListener('pointermove', e => {
  if (!panning) return;
  moved += Math.abs(e.movementX) + Math.abs(e.movementY);
  vx = e.clientX - sx; vy = e.clientY - sy;
  apply();
});
addEventListener('pointerup', () => {
  panning = false;
  viewport.classList.remove('panning');
});

// ---------- 适应窗口 / 定位画面 ----------
function contentBox() {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  cards.forEach(c => {
    const l = parseFloat(c.style.left), t = parseFloat(c.style.top);
    x0 = Math.min(x0, l); y0 = Math.min(y0, t);
    x1 = Math.max(x1, l + c.offsetWidth);
    y1 = Math.max(y1, t + c.offsetHeight);
  });
  return { x0, y0, w: x1 - x0, h: y1 - y0 };
}
function fitAll() {
  const b = contentBox(), r = viewport.getBoundingClientRect();
  const pad = 40;
  k = Math.min((r.width - pad * 2) / b.w, (r.height - pad * 2) / b.h, 1);
  k = Math.max(0.05, k);
  vx = (r.width - b.w * k) / 2 - b.x0 * k;
  vy = (r.height - b.h * k) / 2 - b.y0 * k;
  apply();
}
function focusCard(i) {
  const c = cards[i], r = viewport.getBoundingClientRect();
  const l = parseFloat(c.style.left), t = parseFloat(c.style.top);
  k = Math.min(r.width / (c.offsetWidth + 120), r.height / (c.offsetHeight + 160));
  k = Math.max(0.05, Math.min(k, 2));
  vx = r.width / 2 - (l + c.offsetWidth / 2) * k;
  vy = r.height / 2 - (t + c.offsetHeight / 2) * k;
  apply();
  document.querySelectorAll('#list button').forEach((b, j) =>
    b.classList.toggle('cur', j === i));
  c.animate([{ outline: '3px solid #0066cc' },
             { outline: '3px solid transparent' }], { duration: 900 });
}
function toggleSide() {
  const hid = document.getElementById('side').classList.toggle('hidden');
  document.getElementById('side-tab').style.display = hid ? 'block' : 'none';
}
// 双击空白处适应窗口
viewport.addEventListener('dblclick', e => {
  if (!e.target.closest('.card')) fitAll();
});
// 首次进入：适应窗口
fitAll();
</script>
</body>
</html>
"""


def build_canvas(pages, title="SVG 画面总览") -> str:
    """pages: [(显示名, svg_path), ...] → 自包含 HTML 字符串。"""
    import html as _html
    import json
    data = []
    for name, p in pages:
        p = Path(p)
        svg_text = p.read_text(encoding="utf-8", errors="replace")
        w, h = _read_svg_size(svg_text)
        data.append({"name": name, "src": _inline_svg(p),
                     "w": int(w), "h": int(h)})
    html = _TEMPLATE.replace("__TITLE__", _html.escape(title))
    html = html.replace("__COUNT__", str(len(data)))
    # JSON 注入：data URI 只含 base64 安全字符；页面名另做 "</" 转义，
    # 防止含 </script> 的名字闭合脚本标签（Windows 文件名虽不含 <>，
    # 但名字可能来自其他平台/上游工具，属纵深防御）。
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = html.replace("__PAGES_JSON__", payload)
    return html
