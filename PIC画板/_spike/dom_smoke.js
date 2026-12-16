/**
 * 前端 DOM 级冒烟：用最小 DOM 桩在 Node 里**真正执行** index.html 的内联脚本。
 *
 * 目的：静态检查（--check）只能证明语法对，证明不了
 *   · 初始化的渲染链路会不会抛错
 *   · 画图元 → 刷新列表 → 同步属性 整条调用链通不通
 *   · 编组/解组/图层切换这些交互有没有引用不存在的函数
 *
 * 用法：node dom_smoke.js <index.html 路径>
 */
const fs = require("fs");
const path = require("path");

const htmlPath = process.argv[2];
const html = fs.readFileSync(htmlPath, "utf8");
const m = html.match(/<script>\s*"use strict";([\s\S]*?)<\/script>/);
if (!m) {
  console.error("未找到内联脚本");
  process.exit(2);
}
const code = m[1];

// ---------------- 最小 DOM 桩 ----------------
const errors = [];
let nextId = 1;

class El {
  constructor(tag = "div") {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.style = {};
    this.dataset = {};
    this.classList = {
      _s: new Set(),
      add: (c) => this.classList._s.add(c),
      remove: (c) => this.classList._s.delete(c),
      toggle: (c, on) => (on === undefined ? (this.classList._s.has(c) ? this.classList._s.delete(c) : this.classList._s.add(c)) : (on ? this.classList._s.add(c) : this.classList._s.delete(c))),
      contains: (c) => this.classList._s.has(c),
    };
    this._html = "";
    this._id = "";
    this._value = "";
    this._listeners = {};
  }
  get id() { return this._id; }
  set id(v) { this._id = v; registry[v] = this; }
  get className() { return [...this.classList._s].join(" "); }
  set className(v) { this.classList._s = new Set(String(v).split(/\s+/).filter(Boolean)); }
  get innerHTML() { return this._html; }
  set innerHTML(v) {
    this._html = String(v);
    // 真实浏览器会把 HTML 解析成子节点。桩必须做「最小解析」，
    // 至少把带 onclick 的 .eye / input 元素造出来，
    // 否则 querySelector(".eye") 返回 null，脚本里 `x.onclick = ...` 就炸。
    this.children = [];
    if (!this._html) return;
    const tagRe = /<(\w+)([^>]*)>/g;
    let mt;
    while ((mt = tagRe.exec(this._html))) {
      const tag = mt[1];
      const attrs = mt[2] || "";
      const c = new El(tag);
      const cm = attrs.match(/class="([^"]*)"/);
      if (cm) c.className = cm[1];
      const im = attrs.match(/id="([^"]*)"/);
      if (im) c.id = im[1];
      const vm = attrs.match(/value="([^"]*)"/);
      if (vm) c._value = vm[1];
      this.children.push(c);
    }
  }
  get firstElementChild() { return this.children[0] || null; }
  get value() { return this._value; }
  set value(v) { this._value = v; }
  get textContent() { return this._text || ""; }
  set textContent(v) { this._text = String(v); }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener(t, f) { (this._listeners[t] = this._listeners[t] || []).push(f); }
  removeEventListener() {}
  querySelector(sel) {
    const all = [];
    const walk = (n) => { for (const c of n.children) { all.push(c); walk(c); } };
    walk(this);
    if (sel.startsWith(".")) {
      const cls = sel.slice(1);
      return all.find((c) => c.classList.contains(cls)) || null;
    }
    const parts = sel.split(",").map((s) => s.trim().toUpperCase());
    return all.find((c) => parts.includes(c.tagName)) || null;
  }
  querySelectorAll() { return []; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 1920, height: 960 }; }
  get clientWidth() { return 1600; }
  get clientHeight() { return 900; }
  getContext() { return null; }
}

const registry = {};
function mk(id) { const e = new El("div"); e.id = id; return e; }

// 页面里出现的所有 id
const ids = [
  "tools", "docName", "btnNew", "btnOpen", "btnImport", "zoomLabel",
  "btnZoomOut", "btnZoomIn", "btnFit", "btnRefresh", "btnExport",
  "scroller", "stage", "svgHost", "overlay", "stShapes", "stSel", "stMsg", "stDoc",
  "pgTitle", "pgW", "pgH", "shapeList", "propBody", "layerBar",
  "btnGroup", "btnUngroup", "toast",
];
ids.forEach(mk);
// scroller 需要 firstElementChild.style
registry["scroller"].appendChild(mk("__stageWrap"));

const document = {
  getElementById: (id) => registry[id] || null,
  createElement: (tag) => new El(tag),
  querySelectorAll: (sel) => {
    if (sel === ".tool") return registry["tools"].children;
    if (sel === ".li") return registry["shapeList"].children;
    return [];
  },
  addEventListener: () => {},
  body: new El("body"),
};

// ---------------- fetch 桩 ----------------
const calls = [];
function fakeFetch(url, opts) {
  calls.push({ url, method: (opts && opts.method) || "GET", body: opts && opts.body });
  let payload = { ok: true };
  if (url.includes("/preview")) {
    payload = { svg: '<svg><rect width="1920" height="960" fill="#c0c0c0"/></svg>', pic_size: 100 };
  } else if (url.includes("/health")) {
    payload = { ok: true, drawable: [] };
  } else if (url.includes("/import")) {
    payload = { ok: true, imported: 3, skipped: {}, page: { width: 1920, height: 960 }, shapes: [] };
  } else if (url.includes("/export")) {
    payload = { ok: true, size: 1234, shapes: 5, suffix: ".ai_draft", written: "x.pic.ai_draft" };
  }
  return Promise.resolve({
    ok: true,
    status: 200,
    json: () => Promise.resolve(payload),
    text: () => Promise.resolve(JSON.stringify(payload)),
  });
}

// ---------------- 执行 ----------------
const sandbox = {
  document,
  window: {
    addEventListener: () => {},
    open: () => {},
  },
  fetch: fakeFetch,
  setTimeout: (f, _t) => { try { f(); } catch (e) { errors.push("setTimeout: " + e.message); } return 0; },
  clearTimeout: () => {},
  prompt: () => "test",
  console,
  Math,
  JSON,
  Set,
  Map,
  Object,
  Array,
  Number,
  String,
  RegExp,
  Error,
  parseInt,
  parseFloat,
  isNaN,
  encodeURIComponent,
  decodeURIComponent,
  Promise,
};

let script;
try {
  const fn = new Function(...Object.keys(sandbox), code + "\n; return {S, TOOLS, newShape, shapeBBox, groupSelected, ungroupSelected, renderLayerBar, visiblePayload, refreshList, syncProps, select, setTool, stripBackground: (typeof stripBackground!=='undefined'?stripBackground:null)};");
  script = fn(...Object.values(sandbox));
} catch (e) {
  console.error("脚本执行失败:", e.message);
  console.error(e.stack);
  process.exit(1);
}

const R = [];
function chk(label, cond, detail) {
  R.push({ label, ok: !!cond, detail: detail || "" });
}

// ---- 1. 初始化 ----
chk("脚本可执行", !!script);
chk("TOOLS 已定义", Array.isArray(script.TOOLS) && script.TOOLS.length === 18,
  "工具数=" + (script.TOOLS ? script.TOOLS.length : 0));
chk("工具条已渲染", registry["tools"].children.length === 18,
  "实得 " + registry["tools"].children.length);

// ---- 2. 造图元 ----
const S = script.S;
chk("初始无图元", S.shapes.length === 0);

const kinds = ["Rect", "Ellipse", "RoundRect", "Line", "PolyLine", "Polygon",
  "Text", "DataLink", "Bar", "Pipe", "Chord", "SCArc", "Table", "Panel",
  "Button", "AlmIcon", "RefTemplate"];
let made = 0;
kinds.forEach((k, i) => {
  try {
    const el = script.newShape(k, { x: 100 + i * 10, y: 100 }, { x: 300 + i * 10, y: 200 });
    el.layer = 0;
    S.shapes.push(el);
    made++;
  } catch (e) {
    errors.push("newShape(" + k + "): " + e.message);
  }
});
chk("17 种图元都能创建", made === kinds.length, made + "/" + kinds.length);

// ---- 3. 列表 / 属性 / 选中 ----
try { script.refreshList(); chk("refreshList 无异常", true); }
catch (e) { chk("refreshList 无异常", false, e.message); }
try { script.select(0); chk("select 无异常", true); }
catch (e) { chk("select 无异常", false, e.message); }
try { script.syncProps(); chk("syncProps 无异常", true); }
catch (e) { chk("syncProps 无异常", false, e.message); }

// ---- 4. 图层 ----
try {
  S.layers.push({ id: 1, name: "图层 2", visible: true, locked: false });
  S.curLayer = 1;
  script.renderLayerBar();
  chk("图层切换无异常", registry["layerBar"].children.length >= 2,
    "层数=" + registry["layerBar"].children.length);
} catch (e) { chk("图层切换无异常", false, e.message); }

// ---- 5. 编组 / 解组 ----
S.multi = [0, 1];
const before = S.shapes.length;
try {
  script.groupSelected();
  chk("编组减少 2 个顶层图元", S.shapes.length === before - 1,
    before + " → " + S.shapes.length);
  const grp = S.shapes[S.shapes.length - 1];
  chk("生成 Group", grp.kind === "Group" && (grp.children || []).length === 2);
} catch (e) { chk("编组", false, e.message); }

S.sel = S.shapes.length - 1;
try {
  script.ungroupSelected();
  chk("解组还原数量", S.shapes.length === before, "实得 " + S.shapes.length);
} catch (e) { chk("解组", false, e.message); }

// ---- 6. 隐藏图层不进预览 ----
try {
  S.layers[0].visible = false;
  S.shapes.forEach((s) => (s.layer = 0));
  const p = script.visiblePayload();
  chk("隐藏图层从预览剔除", p.shapes.length === 0, "shapes=" + p.shapes.length);
  const full = { shapes: S.shapes };
  chk("导出仍保留全量", S.shapes.length === before, "全量=" + S.shapes.length);
  S.layers[0].visible = true;
} catch (e) { chk("可见性过滤", false, e.message); }

// ---- 7. 渲染调用 ----
setTimeout(() => {}, 0);
chk("预览请求已发出", calls.some((c) => c.url.includes("/preview")),
  "请求数=" + calls.length);

// ---------------- 结果 ----------------
let fail = 0;
console.log("\n=== 前端 DOM 冒烟 ===");
R.forEach((r) => {
  console.log("  [" + (r.ok ? "OK  " : "FAIL") + "] " + r.label.padEnd(28) + " " + r.detail);
  if (!r.ok) fail++;
});
if (errors.length) {
  console.log("\n运行时错误:");
  errors.forEach((e) => console.log("  - " + e));
}
console.log("\n通过 " + (R.length - fail) + " / " + R.length);
process.exit(fail || errors.length ? 1 : 0);
