"""Convert selected Kenney GLB files into one plain JS data file.
Usage: python -I glb_to_js.py [--kit "Pirate Kit (2.1)"] <glb_dir> <out.js> name1 name2 ...
Node transforms are baked; primitives are merged per material.
Kits that colour with a palette texture (colormap.png, e.g. Pirate Kit) are baked to flat colours:
each triangle takes the texel under its centroid UV; the colours of one model are clustered
(k-means, --colors, default 8) and triangles are grouped per cluster, one mesh per cluster.
Output merges into window.FEYN_KENNEY_DATA, so several kits can be loaded side by side."""
import base64, json, math, os, struct, sys

CT = {5120: ('b', 1), 5121: ('B', 1), 5122: ('h', 2), 5123: ('H', 2), 5125: ('I', 4), 5126: ('f', 4)}
NC = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}

def read_glb(path):
    b = open(path, 'rb').read()
    assert b[:4] == b'glTF'
    clen, _ = struct.unpack_from('<II', b, 12)
    j = json.loads(b[20:20 + clen])
    off = 20 + clen
    blen, btype = struct.unpack_from('<II', b, off)
    assert btype == 0x004E4942
    return j, b[off + 8: off + 8 + blen]

def accessor(j, binc, i):
    a = j['accessors'][i]
    bv = j['bufferViews'][a['bufferView']]
    fmt, size = CT[a['componentType']]
    n = NC[a['type']]
    stride = bv.get('byteStride', size * n)
    base = bv.get('byteOffset', 0) + a.get('byteOffset', 0)
    out = []
    for k in range(a['count']):
        out.append(struct.unpack_from('<' + fmt * n, binc, base + k * stride))
    return out

def mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]

def trs(n):
    if 'matrix' in n:
        m = n['matrix']
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    tx, ty, tz = n.get('translation', [0, 0, 0])
    x, y, z, w = n.get('rotation', [0, 0, 0, 1])
    sx, sy, sz = n.get('scale', [1, 1, 1])
    r = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    s = [sx, sy, sz]
    return [[r[i][0] * s[0], r[i][1] * s[1], r[i][2] * s[2], [tx, ty, tz][i]] for i in range(3)] + [[0, 0, 0, 1]]

def normal_matrix(m):
    a = [row[:3] for row in m[:3]]
    det = (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1]) - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
           + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    inv = [[(a[(j + 1) % 3][(i + 1) % 3] * a[(j + 2) % 3][(i + 2) % 3] - a[(j + 1) % 3][(i + 2) % 3] * a[(j + 2) % 3][(i + 1) % 3]) / det
            for j in range(3)] for i in range(3)]
    return [[inv[j][i] for j in range(3)] for i in range(3)]  # transpose of inverse

_palettes = {}
def palette(path):
    if path not in _palettes:
        from PIL import Image
        _palettes[path] = Image.open(path).convert('RGB')
    return _palettes[path]

def texel(img, u, v):
    w, h = img.size
    x = min(w - 1, max(0, int((u % 1.0) * w)))
    y = min(h - 1, max(0, int((v % 1.0) * h)))
    return [round(c / 255, 4) for c in img.getpixel((x, y))]   # models.js 以 sRGB 讀 color

N_COLORS = 8

def kmeans(cols, k, iters=30):
    """把每個三角形的顏色分成 k 群（以三角形數量加權，從最不一樣的顏色開始選初始中心）。"""
    uniq = sorted(set(map(tuple, cols)))
    d2 = lambda a, b: sum((x - y) ** 2 for x, y in zip(a, b))
    cents = [max(uniq, key=lambda c: cols.count(list(c)))]
    while len(cents) < min(k, len(uniq)):
        cents.append(max(uniq, key=lambda c: min(d2(c, m) for m in cents)))
    for _ in range(iters):
        label = [min(range(len(cents)), key=lambda i: d2(c, cents[i])) for c in cols]
        new = []
        for i in range(len(cents)):
            mem = [c for c, l in zip(cols, label) if l == i]
            new.append([sum(x) / len(mem) for x in zip(*mem)] if mem else cents[i])
        if new == cents:
            break
        cents = new
    return cents, [min(range(len(cents)), key=lambda i: d2(c, cents[i])) for c in cols]

def convert(path):
    j, binc = read_glb(path)
    mats = j.get('materials', [])
    groups = {}
    def tex_of(mat):
        t = mat.get('pbrMetallicRoughness', {}).get('baseColorTexture')
        if t is None:
            return None
        img = j['images'][j['textures'][t['index']]['source']]
        return palette(os.path.join(os.path.dirname(path), img['uri']))
    def add(key, color, pos, nrm, idx):
        g = groups.setdefault(key, {'color': color, 'pos': [], 'nrm': [], 'idx': []})
        base = len(g['pos']) // 3
        remap = {}
        for i in idx:
            if i not in remap:
                remap[i] = base + len(remap)
                g['pos'] += pos[i]
                g['nrm'] += nrm[i]
            g['idx'].append(remap[i])
    def visit(ni, parent):
        n = j['nodes'][ni]
        m = mat_mul(parent, trs(n))
        if 'mesh' in n:
            nm = normal_matrix(m)
            for pr in j['meshes'][n['mesh']]['primitives']:
                assert pr.get('mode', 4) == 4
                mi = pr.get('material', 0)
                mat = mats[mi] if mi < len(mats) else {}
                pos = [[sum(m[i][k] * (p[k] if k < 3 else 1) for k in range(4)) for i in range(3)]
                       for p in accessor(j, binc, pr['attributes']['POSITION'])]
                nrm = []
                for q in accessor(j, binc, pr['attributes']['NORMAL']):
                    v = [sum(nm[i][k] * q[k] for k in range(3)) for i in range(3)]
                    l = math.sqrt(sum(c * c for c in v)) or 1
                    nrm.append([c / l for c in v])
                idx = [t[0] for t in accessor(j, binc, pr['indices'])] if 'indices' in pr else list(range(len(pos)))
                img = tex_of(mat)
                if img is None:
                    add(mat.get('name', str(mi)), mat.get('pbrMetallicRoughness', {}).get('baseColorFactor', [1, 1, 1, 1])[:3], pos, nrm, idx)
                else:
                    uv = accessor(j, binc, pr['attributes']['TEXCOORD_0'])
                    for t in range(0, len(idx), 3):
                        tri = idx[t:t + 3]
                        c = texel(img, sum(uv[i][0] for i in tri) / 3, sum(uv[i][1] for i in tri) / 3)
                        textured.append((c, [pos[i] for i in tri], [nrm[i] for i in tri]))
        for c in n.get('children', []):
            visit(c, m)
    textured = []
    ident = [[1 if i == k else 0 for k in range(4)] for i in range(4)]
    for root in j['scenes'][j.get('scene', 0)]['nodes']:
        visit(root, ident)
    if textured:
        cents, label = kmeans([c for c, _, _ in textured], N_COLORS)
        for (c, p3, n3), k in zip(textured, label):
            cc = [round(x, 4) for x in cents[k]]
            add('pal_%02x%02x%02x' % tuple(round(x * 255) for x in cc), cc, p3, n3, [0, 1, 2])
    parts = []
    for name, g in groups.items():
        nv = len(g['pos']) // 3
        ifmt = 'H' if nv < 65536 else 'I'
        enc = lambda fmt, arr: base64.b64encode(struct.pack('<%d%s' % (len(arr), fmt), *arr)).decode()
        parts.append({'mat': name, 'color': [round(c, 4) for c in g['color']], 'pos': enc('f', g['pos']),
                      'nrm': enc('f', g['nrm']), 'idx': enc(ifmt, g['idx']), 'i32': ifmt == 'I'})
    return parts

if __name__ == '__main__':
    args = sys.argv[1:]
    kit = 'Nature Kit (2.1)'
    while args[0].startswith('--'):
        if args[0] == '--kit':
            kit = args[1]
        elif args[0] == '--colors':
            N_COLORS = int(args[1])
        args = args[2:]
    src, out, names = args[0], args[1], args[2:]
    data = {n: convert(f'{src}/{n}.glb') for n in names}
    header = (f'/* Kenney {kit} 的部分模型，由 GLB 轉成純 JS 資料，供 models.js 的 FEYN.kenney() 使用。\n'
              ' * 原作者：Kenney (www.kenney.nl)，授權：CC0 1.0（見 client/web/KENNEY_LICENSE.txt）。\n'
              ' * 此檔為自動產生（client/tools/glb_to_js.py），請勿手動修改。 */\n')
    with open(out, 'w', encoding='utf-8') as f:
        f.write(header + 'window.FEYN_KENNEY_DATA = Object.assign(window.FEYN_KENNEY_DATA || {}, '
                + json.dumps(data, separators=(',', ':')) + ');\n')
    print('wrote', out, sum(len(json.dumps(v)) for v in data.values()) // 1024, 'KB')
