# -*- coding: utf-8 -*-
"""运行时截图 -> 面板结构化 JSON（文档坐标）。

用法:
  python shot2json.py 截图.png [-o 输出目录] [--doc 1920x960] [--zoom 2] [--no-ocr]
                              [--crop x0,y0,x1,y1]

流程: 自动标定文档区(白色边框线) -> 归一化到文档坐标 -> Windows OCR 草稿
      -> 聚类成面板(位号行 + 数值行) -> panels.json + doc.png + overlay.png

说明:
  · 坐标一律为文档坐标(0..doc_w, 0..doc_h)，可直接和 .pic 图形坐标对照。
  · OCR 是草稿: 数值可靠，短前缀(TI/C、PI/C)可能被吞成乱码 -> review=true，
    绑定前需人工/AI 按 overlay.png 或 doc.png 核对。
  · 只依赖 Pillow + Windows 自带 OCR(Windows.Media.Ocr)，无需联网。
"""
import os, sys, re, json, argparse, subprocess, tempfile

try:
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit('需要 Pillow: pip install pillow')

WHITE = 235
ROW_THR = 0.90
COL_THR = 0.90
PS1 = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ocr_win.ps1')


# ---------- 标定 ----------

def _groups(flags):
    out, cur = [], []
    for i, v in enumerate(flags):
        if v:
            cur.append(i)
        elif cur:
            out.append((cur[0], cur[-1]))
            cur = []
    if cur:
        out.append((cur[0], cur[-1]))
    return out


def calibrate(im, doc_w=1920, doc_h=960):
    w, h = im.size
    px = im.load()
    step = 2
    rows = []
    for y in range(h):
        c = 0
        for x in range(0, w, step):
            r, g, b = px[x, y]
            if r > WHITE and g > WHITE and b > WHITE:
                c += 1
        rows.append(c / (w / step))
    rg = _groups([v > ROW_THR for v in rows])
    if len(rg) < 2:
        return None
    y0, y1 = rg[0][0], rg[-1][1]
    cols = []
    for x in range(w):
        c = 0
        for y in range(y0, y1 + 1, step):
            r, g, b = px[x, y]
            if r > WHITE and g > WHITE and b > WHITE:
                c += 1
        cols.append(c / ((y1 - y0) / step + 1))
    cg = _groups([v > COL_THR for v in cols])
    if len(cg) >= 2:
        x0, x1 = cg[0][0], cg[-1][1]
    else:
        x0, x1 = 0, w
    return {
        'x0': x0, 'y0': y0, 'x1': x1, 'y1': y1,
        'dx': x0, 'dy': y0,
        'sx': round((x1 - x0) / float(doc_w), 4),
        'sy': round((y1 - y0) / float(doc_h), 4),
        'method': 'white-border',
    }


# ---------- Windows OCR ----------

def run_ocr(img_path, out_json):
    if not os.path.exists(PS1):
        raise RuntimeError('缺少 ocr_win.ps1（应与 shot2json.py 同目录）')
    cmd = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
           '-File', PS1, img_path, out_json]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if not os.path.exists(out_json):
        msg = (p.stdout or '') + (p.stderr or '')
        raise RuntimeError('Windows OCR 失败: %s' % msg.strip()[:400])
    with open(out_json, encoding='utf-8-sig') as f:
        return json.load(f)


# ---------- 文本整理 ----------

_DASH = {'\u2014': '-', '\u2013': '-', '\uff0d': '-', '\u2212': '-'}
_DOT = {'\uff0e': '.', '\u3002': '.', '\u00b7': '.'}


def squeeze(s):
    s = ''.join(_DASH.get(ch, ch) for ch in s)
    s = ''.join(_DOT.get(ch, ch) for ch in s)
    return re.sub(r'\s+', '', s)


TAG_RE = re.compile(r'^(.*?)([0-9]{3,6})([A-Za-z_\-]{0,6})$')
NUM_RE = re.compile(r'^[-+]?(?:[0-9]+(?:\.[0-9]+)?|-[0-9.]+)(℃|%|MPa|kPa|t/h|kg/h|m3/h|t|m3|h|s|rpm)?$')
VALUE_RE = re.compile(r'(?<![0-9.])([0-9]{1,5}(?:\.[0-9]+)?)(℃|%|MPa|kPa|t/h|kg/h|m3/h)?')


def classify(s, hdoc):
    """返回 ('tag'|'value'|None, 解析结果)"""
    m = TAG_RE.match(s)
    if m and hdoc <= 24:
        pre, dig, suf = m.group(1), m.group(2), m.group(3)
        letters = ''.join(re.findall(r'[A-Za-z]', pre))
        junk = re.sub(r'[A-Za-z\-\s]', '', pre)
        # 前缀被 OCR 吞掉时只剩数字；5 位且落在常见位号段，仍收作候选
        bare = not letters and not junk and len(dig) == 5 and 10000 <= int(dig) <= 69999
        if letters or bare:
            return 'tag', {
                'letters': letters.upper(),
                'digits': dig,
                'suffix': suf.upper(),
                'prefix_raw': pre,
                'junk': junk,
                'bare': bare,
            }
    if NUM_RE.match(s):
        return 'value', {'num': squeeze(s)}
    return None, None


# ---------- 面板聚类 ----------

def build_panels(lines):
    tags, values, other = [], [], []
    for L in lines:
        kind, info = classify(L['text_s'], L['h'])
        L['kind'] = kind
        L['info'] = info
        if kind == 'tag':
            tags.append(L)
        elif kind == 'value':
            values.append(L)
        else:
            other.append(L)

    used = set()
    panels = []
    tags.sort(key=lambda L: (L['y'], L['x']))
    seen = []
    for t in tags:
        dig = t['info']['digits']
        dup = any(d == dig and abs(y - t['y']) < 24 and abs(x - t['x']) < 80
                  for d, x, y in seen)
        if dup:
            continue
        seen.append((dig, t['x'], t['y']))
        cx = t['x'] + t['w'] / 2
        cand = []
        for j, v in enumerate(values):
            if j in used:
                continue
            dy = v['y'] - t['y']
            if -2 <= dy <= 46:
                vx = v['x'] + v['w'] / 2
                if abs(vx - cx) <= 70 or (v['x'] < t['x'] + t['w'] + 20 and v['x'] + v['w'] > t['x'] - 20):
                    cand.append((abs(vx - cx), j))
        cand.sort()
        vals = []
        for _, j in cand[:2]:
            used.add(j)
            vals.append(values[j])

        xs = [t['x']] + [v['x'] for v in vals]
        ys = [t['y']] + [v['y'] for v in vals]
        xe = [t['x'] + t['w']] + [v['x'] + v['w'] for v in vals]
        ye = [t['y'] + t['h']] + [v['y'] + v['h'] for v in vals]
        info = t['info']
        review = bool(info['junk']) or info['bare'] or len(info['digits']) < 5
        panels.append({
            'id': len(panels) + 1,
            'bbox': [round(min(xs), 1), round(min(ys), 1),
                     round(max(xe) - min(xs), 1), round(max(ye) - min(ys), 1)],
            'tag_bbox': [round(t['x'], 1), round(t['y'], 1), round(t['w'], 1), round(t['h'], 1)],
            'tag_raw': t['text'],
            'tag_letters': info['letters'],
            'tag_digits': info['digits'],
            'tag_suffix': info['suffix'],
            'prefix_raw': info['prefix_raw'],
            'review': review,
            'values': [{'raw': v['text'], 'num': squeeze(v['text'])} for v in vals],
        })
    return panels, other


# ---------- 主流程 ----------

def main():
    ap = argparse.ArgumentParser(description='运行时截图 -> 面板 JSON（文档坐标）')
    ap.add_argument('shot')
    ap.add_argument('-o', '--outdir', default='')
    ap.add_argument('--doc', default='1920x960')
    ap.add_argument('--zoom', type=int, default=2)
    ap.add_argument('--crop', default='', help='人工裁剪框 x0,y0,x1,y1（截图像素，一般不用）')
    ap.add_argument('--no-ocr', action='store_true')
    args = ap.parse_args()

    doc_w, doc_h = [int(x) for x in args.doc.lower().split('x')]
    src = os.path.abspath(args.shot)
    im = Image.open(src).convert('RGB')

    if args.crop:
        x0, y0, x1, y1 = [int(float(x)) for x in args.crop.split(',')]
        cal = {'x0': x0, 'y0': y0, 'x1': x1, 'y1': y1, 'dx': x0, 'dy': y0,
               'sx': round((x1 - x0) / float(doc_w), 4),
               'sy': round((y1 - y0) / float(doc_h), 4), 'method': 'manual'}
    elif im.size == (doc_w, doc_h):
        cal = {'x0': 0, 'y0': 0, 'x1': doc_w, 'y1': doc_h, 'dx': 0, 'dy': 0,
               'sx': 1.0, 'sy': 1.0, 'method': 'exact'}
    else:
        cal = calibrate(im, doc_w, doc_h)
        if cal is None:
            sys.exit('标定失败: 找不到文档区上下白色边框线。请确认截图含完整文档区，或用 --crop 指定。')

    doc = im.crop((cal['x0'], cal['y0'], cal['x1'], cal['y1'])).resize(
        (doc_w, doc_h), Image.LANCZOS)

    outdir = os.path.abspath(args.outdir or os.path.join(
        os.path.dirname(src), os.path.splitext(os.path.basename(src))[0] + '.shot'))
    os.makedirs(outdir, exist_ok=True)
    doc_png = os.path.join(outdir, 'doc.png')
    doc.save(doc_png)

    meta = {
        'schema': 'supcon-shot/1',
        'source': src,
        'shot': list(im.size),
        'doc': [doc_w, doc_h],
        'calib': cal,
        'ocr': None,
    }
    panels, other = [], []
    if not args.no_ocr:
        zoom = args.zoom
        big = doc.resize((doc_w * zoom, doc_h * zoom), Image.LANCZOS)
        tmp = tempfile.mkdtemp(prefix='shot2json_')
        ip, jp = os.path.join(tmp, 'doc_z%d.png' % zoom), os.path.join(tmp, 'ocr.json')
        big.save(ip)
        try:
            res = run_ocr(ip, jp)
        except RuntimeError as e:
            sys.exit(str(e))
        lines = []
        for L in res.get('lines', []):
            lines.append({
                'text': L['text'],
                'text_s': squeeze(L['text']),
                'x': L['x'] / zoom, 'y': L['y'] / zoom,
                'w': L['w'] / zoom, 'h': L['h'] / zoom,
            })
        panels, other = build_panels(lines)
        meta['ocr'] = {'engine': 'Windows.Media.Ocr', 'lang': res.get('lang'),
                       'zoom': zoom, 'lines': len(lines)}

    meta['counts'] = {
        'panels': len(panels),
        'review': sum(1 for p in panels if p['review']),
        'other_lines': len(other),
    }
    meta['panels'] = panels
    meta['other_lines'] = [{'text': L['text'], 'bbox': [round(L['x'], 1), round(L['y'], 1),
                                                       round(L['w'], 1), round(L['h'], 1)]}
                           for L in other]
    js = os.path.join(outdir, 'panels.json')
    with open(js, 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)

    ov = doc.copy()
    d = ImageDraw.Draw(ov)
    for p in panels:
        x, y, w, h = p['bbox']
        color = (220, 60, 60) if p['review'] else (30, 140, 60)
        d.rectangle([x, y, x + w, y + h], outline=color, width=2)
        d.text((x + 2, max(0, y - 12)), '#%d %s%s' % (p['id'], p['tag_letters'], p['tag_digits']),
               fill=color)
    overlay = os.path.join(outdir, 'overlay.png')
    ov.save(overlay)

    # 名条拼图: 每个面板的位号行放大后排成网格，方便逐条核对
    if panels:
        cw, chh, cols = 340, 66, 4
        rows = (len(panels) + cols - 1) // cols
        sheet = Image.new('RGB', (cols * cw, rows * chh), (255, 255, 255))
        sd = ImageDraw.Draw(sheet)
        for p in panels:
            tx, ty, tw, th = p['tag_bbox']
            pad_l = 44
            box = (int(max(0, tx - pad_l)), int(max(0, ty - 2)),
                   int(min(doc_w, tx + tw + 26)), int(min(doc_h, ty + th + 2)))
            crop = doc.crop(box)
            z = min(6.0, (cw - 10) / float(crop.width), 44.0 / crop.height)
            crop = crop.resize((max(1, int(crop.width * z)), max(1, int(crop.height * z))), Image.LANCZOS)
            k = p['id'] - 1
            cx, cy = (k % cols) * cw, (k // cols) * chh
            sheet.paste(crop, (cx + 4, cy + 17))
            label = '#%d %s%s' % (p['id'], p['tag_letters'], p['tag_digits'])
            sd.text((cx + 4, cy + 3), label, fill=(200, 30, 30) if p['review'] else (20, 120, 60))
        strips = os.path.join(outdir, 'strips.png')
        sheet.save(strips)
    else:
        strips = None

    c = meta['calib']
    print('截图 %dx%d  文档区 x %d..%d y %d..%d  缩放 %.4f/%.4f' % (
        im.size[0], im.size[1], c['x0'], c['x1'], c['y0'], c['y1'], c['sx'], c['sy']))
    print('面板 %d 条（待复核 %d）' % (meta['counts']['panels'], meta['counts']['review']))
    for p in panels[:12]:
        v = ' / '.join(x['num'] for x in p['values'])
        print('  #%-3d %-8s %-6s %-10s %s' % (
            p['id'], p['tag_letters'], p['tag_digits'], v,
            'REVIEW' if p['review'] else ''))
    if len(panels) > 12:
        print('  ...')
    print('->', js)
    print('->', overlay)
    if strips:
        print('->', strips)
    return 0


if __name__ == '__main__':
    sys.exit(main())
