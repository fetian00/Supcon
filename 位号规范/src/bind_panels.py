# -*- coding: utf-8 -*-
"""面板绑定：AI 读图得到的 panels.json + .pic -> 绑定后的 .pic。

用法:
  python bind_panels.py list  --pic 画面.pic [--json panels.list.json]
  python bind_panels.py apply --pic 画面.fixed.pic --panels panels.json
                             [--prefix 1113_] [--out 画面.bound.pic]
                             [--pos-tol 0] [--dry-run]

panels.json 格式（AI 读图产出，最小集）:
  {"doc":[1920,960],
   "panels":[{"name":"CCS-TI60403A-C","value":"41.8","bbox":[x,y,w,h]}, ...]}
  name 必填；bbox 可省略（有 bbox 时用于重名消歧/位置兜底）。

匹配规则:
  · 名称归一化（大小写/分隔符不敏感）后精确匹配；重名用 bbox 就近消歧；
  · 默认不按位置硬绑（--pos-tol 0）；给 --pos-tol 才允许"名称未命中"时按位置兜底；
  · 一对一，匹配不上的两侧都会列出来，绝不猜。

安全: 只改 Shape 流里的 RefTemplate 槽位；其余流字节不变；尾随/间隙由
sdf_writer.PicFile 原样保留；拒绝覆盖源文件。
"""
import sys, os, json, re, argparse
import sdf_writer as W

# 槽位配方（取自 1113 柴油加氢实测；换项目必须先取证，见包内 docs/绑定配方.md）
RECIPES = [
    ('AI', 'datalink_AI点显示', [('X', 'X'), ('VALUE', '{tag}'), ('NAME', '{disp}')]),
    ('PID', 'datalink_PID控制', [('A', 'A'), ('M', 'M'), ('PIC10101', '{disp}'),
                                 ('1110PIC10101', '{tag}'), ('X', 'X'), ('C', 'C'), ('S', 'S')]),
    ('MANUAL', 'datalink_手操器', [('VALUE', '{tag}'), ('MANUAL', '{disp}')]),
    ('ACC', 'datalink_流量累积', [('FIQ', '{disp}'), ('VALUE', '{tag}')]),
    ('DIO', 'DIO_21V_FC', [('DIO21V', '{tag}')]),
    ('MOTOR', 'MOTOR.template', [('MOTOR', '{tag}')]),
    ('VALVE', 'CVLV_', [('VALUE', '{tag}')]),
    ('BAR', 'V_BAR_LIC', [('1118_LICA_10702', '{tag}')]),
    ('STATE', '手自动状态', [('207_HIC_4003_116', '{tag}')]),
]


def txt(v):
    return v.rstrip(b'\x00').decode('gbk', 'replace') if isinstance(v, bytes) else str(v)


def gb(t):
    return t.encode('gbk') + b'\x00'


def kind_of(path):
    for kind, match, _ in RECIPES:
        if match in path:
            return kind
    return ''


def recipe_of(kind):
    for k, _, slots in RECIPES:
        if k == kind:
            return slots
    return []


def props(node):
    return {c.name: c for c in node.value if c.tag not in (3, 4)}


def iter_panels(records):
    for r in records:
        if r.tag in (3, 4):
            p = props(r)
            if 'strRefTemplatePath' in p and 'nTagReplaceCount' in p:
                yield r, p
            yield from iter_panels(r.value)


def pstr(p, key, default=''):
    c = p.get(key)
    return txt(c.value) if c is not None and c.tag == 0x02 else default


def pint(p, key, default=0):
    c = p.get(key)
    return int(c.value) if c is not None and c.tag in (0x10, 0x08) else default


def slot(p, key):
    for i in range(pint(p, 'nTagReplaceCount')):
        if pstr(p, 'OldTag%d' % i) == key:
            return pstr(p, 'NewTag%d' % i)
    return ''


def slot_pairs(p):
    return [(pstr(p, 'OldTag%d' % i), pstr(p, 'NewTag%d' % i))
            for i in range(pint(p, 'nTagReplaceCount'))]


def display_slot(kind):
    for old, new in recipe_of(kind):
        if new == '{disp}':
            return old
    return ''


def tag_slot(kind):
    for old, new in recipe_of(kind):
        if new == '{tag}':
            return old
    return ''


def current_display(p, kind):
    ds = display_slot(kind)
    d = slot(p, ds) if ds else ''
    if d:
        return d
    cands = [new for old, new in slot_pairs(p) if new and new != old]
    return cands[-1] if cands else ''


def bound(p, kind):
    ts = tag_slot(kind)
    if ts:
        new = slot(p, ts)
        return bool(new) and new != ts
    if not pint(p, 'nTagReplaceCount'):
        return False
    return any(new and new != old for old, new in slot_pairs(p))


def norm(name):
    return re.sub(r'[^0-9A-Za-z]', '', name).upper()


def is_taglike(t):
    if not t or len(t) > 24:
        return False
    if not re.fullmatch(r'[0-9A-Za-z]+(?:[-_][0-9A-Za-z]+)*', t):
        return False
    return bool(re.search(r'[A-Za-z]', t)) and bool(re.search(r'\d', t))


def set_str(p, key, val):
    c = p.get(key)
    if c is None:
        c = W.Rec(0x02, key, gb(val))
        p[key] = c
        return c
    c.tag = 0x02
    c.value = gb(val)
    return c


def set_slots(node, pairs):
    attrs = node.value
    olds = []
    n = 0
    for c in attrs:
        if c.name == 'nTagReplaceCount':
            n = int(c.value)
            break
    for i in range(n):
        o = next((c for c in attrs if c.name == 'OldTag%d' % i), None)
        olds.append(txt(o.value) if o is not None else None)

    if olds == [o for o, _ in pairs]:
        for i, (_, new) in enumerate(pairs):
            c = next((c for c in attrs if c.name == 'NewTag%d' % i), None)
            if c is None:
                c = W.Rec(0x02, 'NewTag%d' % i, b'')
                attrs.append(c)
            c.tag = 0x02
            c.value = gb(new)
        return 'inplace'

    is_slot = lambda c: c.name.startswith('OldTag') or c.name.startswith('NewTag')
    keep = [c for c in attrs if not is_slot(c)]
    pos = len(keep)
    base = next((i for i, c in enumerate(attrs) if c.name == 'OldTag0'), None)
    if base is None:
        for i, c in enumerate(keep):
            if c.name == 'dbScaleW':
                pos = i + 1
    else:
        prev = None
        for c in attrs[:base]:
            if not is_slot(c):
                prev = c
        pos = keep.index(prev) + 1 if prev is not None else 0

    newattrs = []
    for i, (old, new) in enumerate(pairs):
        newattrs.append(W.Rec(0x02, 'OldTag%d' % i, gb(old)))
        newattrs.append(W.Rec(0x02, 'NewTag%d' % i, gb(new)))
    node.value = keep[:pos] + newattrs + keep[pos:]
    for c in node.value:
        if c.name == 'nTagReplaceCount':
            c.tag = 0x10
            c.value = len(pairs)
    return 'rebuild'


def load_pic(path):
    with open(path, 'rb') as f:
        return W.PicFile(f.read())


def panels_of(pic):
    out = []
    for node, p in iter_panels(pic.streams['Shape']):
        path = pstr(p, 'strRefTemplatePath')
        kind = kind_of(path)
        out.append({
            'node': node, 'kind': kind,
            'path': path,
            'pos': (pint(p, 'posX'), pint(p, 'posY')),
            'display': current_display(p, kind),
            'tag': slot(p, tag_slot(kind)) if kind else '',
            'bound': bound(p, kind),
            'count': pint(p, 'nTagReplaceCount'),
            'name': txt(node.name),
        })
    return out


def load_json(path):
    with open(path, encoding='utf-8-sig') as f:
        d = json.load(f)
    panels = d.get('panels', d) if isinstance(d, dict) else d
    out = []
    for e in panels:
        name = e.get('name') or e.get('display') or ''
        if not name and e.get('tag_digits'):
            pre = e.get('tag_letters', '')
            name = (pre + '-' if pre else '') + e['tag_digits'] + e.get('tag_suffix', '')
        if not name:
            continue
        out.append({'name': name, 'bbox': e.get('bbox'), 'value': e.get('value')})
    return d, out


def cmd_list(args):
    pic = load_pic(args.pic)
    ps = panels_of(pic)
    rows = []
    for i, p in enumerate(ps, 1):
        rows.append({'id': i, 'kind': p['kind'], 'display': p['display'],
                     'tag': p['tag'], 'bound': p['bound'],
                     'pos': list(p['pos']), 'count': p['count']})
    from collections import Counter
    c = Counter(r['kind'] or '(无配方)' for r in rows)
    print('面板 %d 个: %s' % (len(rows), dict(c)))
    for r in rows:
        if not args.all:
            continue
        print('  #%-3d %-6s %-18s %-20s %s%s' % (
            r['id'], r['kind'], r['display'], r['tag'],
            '已绑' if r['bound'] else '未绑', '' if r['kind'] else '  [无配方]'))
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
        print('->', args.json)
    return 0


def cmd_apply(args):
    src = os.path.abspath(args.pic)
    dst = os.path.abspath(args.out or (os.path.splitext(src)[0] + '.bound.pic'))
    if dst == src:
        print('拒绝：输出路径与源文件相同')
        return 2
    pic = load_pic(src)
    ps = panels_of(pic)
    _, jp = load_json(args.panels)
    prefix = args.prefix or ''

    by_name = {}
    for i, p in enumerate(ps):
        n = norm(p['display'])
        if n:
            by_name.setdefault(n, []).append(i)

    used, matched, no_match = set(), [], []
    for e in jp:
        n = norm(e['name'])
        cand = [i for i in by_name.get(n, []) if i not in used]
        if len(cand) > 1 and e.get('bbox'):
            bx, by = e['bbox'][0], e['bbox'][1]
            cand.sort(key=lambda i: (ps[i]['pos'][0] - bx) ** 2 + (ps[i]['pos'][1] - by) ** 2)
        idx = cand[0] if cand else None
        if idx is None and args.pos_tol > 0 and e.get('bbox'):
            bx, by = e['bbox'][0] + 8, e['bbox'][1] + 6
            free = [i for i in range(len(ps)) if i not in used and ps[i]['kind']]
            free.sort(key=lambda i: (ps[i]['pos'][0] - bx) ** 2 + (ps[i]['pos'][1] - by) ** 2)
            if free:
                d = ((ps[free[0]]['pos'][0] - bx) ** 2 + (ps[free[0]]['pos'][1] - by) ** 2) ** 0.5
                if d <= args.pos_tol:
                    idx = free[0]
        if idx is None:
            no_match.append(e)
            continue
        used.add(idx)
        matched.append((idx, e))

    log = []
    for idx, e in matched:
        p = ps[idx]
        if not p['kind']:
            no_match.append(e)
            continue
        disp = e['name']
        if not is_taglike(disp):
            no_match.append(e)
            continue
        tag = prefix + disp.replace('-', '_')
        pairs = [(old, new.replace('{disp}', disp).replace('{tag}', tag))
                 for old, new in recipe_of(p['kind'])]
        mode = set_slots(p['node'], pairs)
        log.append({'panel': p['name'], 'kind': p['kind'], 'display': disp,
                    'tag': tag, 'mode': mode})

    print('面板 %d / JSON %d / 匹配 %d' % (len(ps), len(jp), len(log)))
    if no_match:
        print('未匹配 %d 条：' % len(no_match))
        for e in no_match[:40]:
            print('   %s' % e['name'])
        if len(no_match) > 40:
            print('   ...')
    free = [p for i, p in enumerate(ps) if i not in used and p['kind'] and not p['bound']]
    if free:
        print('未用的未绑面板 %d 条（前 30）：' % len(free))
        for p in free[:30]:
            print('   %-6s %-20s pos=%s' % (p['kind'], p['display'], p['pos']))

    if args.dry_run:
        print('dry-run：未写文件')
        return 0
    others = {k: v for k, v in pic.streams.items() if k != 'Shape'}
    out = pic.build(compress=True)
    new = W.PicFile(out)
    for k, v in others.items():
        assert W.serialize_stream(new.streams[k]) == W.serialize_stream(v), 'stream %s changed' % k
    with open(dst, 'wb') as f:
        f.write(out)
    print('wrote %s  %d bytes (src %d, 尾随 %d B 保留)' % (
        dst, len(out), os.path.getsize(src), len(pic.trailing)))
    lg = os.path.splitext(dst)[0] + '.bindlog.json'
    with open(lg, 'w', encoding='utf-8') as f:
        json.dump({'matched': log, 'unmatched': [e['name'] for e in no_match],
                   'prefix': prefix}, f, ensure_ascii=False, indent=1)
    print('log ->', lg)
    return 0


def main():
    ap = argparse.ArgumentParser(description='panels.json + .pic -> 绑定后的 .pic')
    sub = ap.add_subparsers(dest='cmd', required=True)

    a = sub.add_parser('list')
    a.add_argument('--pic', required=True)
    a.add_argument('--json', default='')
    a.add_argument('--all', action='store_true')
    a.set_defaults(func=cmd_list)

    b = sub.add_parser('apply')
    b.add_argument('--pic', required=True)
    b.add_argument('--panels', required=True)
    b.add_argument('--prefix', default='')
    b.add_argument('--out', default='')
    b.add_argument('--pos-tol', type=float, default=0)
    b.add_argument('--dry-run', action='store_true')
    b.set_defaults(func=cmd_apply)

    args = ap.parse_args()
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
