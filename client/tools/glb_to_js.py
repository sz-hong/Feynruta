"""Convert selected Kenney GLB files (flat-colour, no textures) into one plain JS data file.
Usage: python -I glb_to_js.py <glb_dir> <out.js> name1 name2 ...
Node transforms are baked; primitives are merged per material."""
import base64, json, math, struct, sys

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

def convert(path):
    j, binc = read_glb(path)
    mats = j.get('materials', [])
    groups = {}
    def visit(ni, parent):
        n = j['nodes'][ni]
        m = mat_mul(parent, trs(n))
        if 'mesh' in n:
            nm = normal_matrix(m)
            for pr in j['meshes'][n['mesh']]['primitives']:
                assert pr.get('mode', 4) == 4
                mi = pr.get('material', 0)
                mat = mats[mi] if mi < len(mats) else {}
                key = mat.get('name', str(mi))
                g = groups.setdefault(key, {'color': mat.get('pbrMetallicRoughness', {}).get('baseColorFactor', [1, 1, 1, 1])[:3], 'pos': [], 'nrm': [], 'idx': []})
                pos = accessor(j, binc, pr['attributes']['POSITION'])
                nrm = accessor(j, binc, pr['attributes']['NORMAL'])
                idx = [t[0] for t in accessor(j, binc, pr['indices'])] if 'indices' in pr else list(range(len(pos)))
                base = len(g['pos']) // 3
                for p in pos:
                    g['pos'] += [sum(m[i][k] * (p[k] if k < 3 else 1) for k in range(4)) for i in range(3)]
                for q in nrm:
                    v = [sum(nm[i][k] * q[k] for k in range(3)) for i in range(3)]
                    l = math.sqrt(sum(c * c for c in v)) or 1
                    g['nrm'] += [c / l for c in v]
                g['idx'] += [base + i for i in idx]
        for c in n.get('children', []):
            visit(c, m)
    ident = [[1 if i == k else 0 for k in range(4)] for i in range(4)]
    for root in j['scenes'][j.get('scene', 0)]['nodes']:
        visit(root, ident)
    parts = []
    for name, g in groups.items():
        nv = len(g['pos']) // 3
        ifmt = 'H' if nv < 65536 else 'I'
        enc = lambda fmt, arr: base64.b64encode(struct.pack('<%d%s' % (len(arr), fmt), *arr)).decode()
        parts.append({'mat': name, 'color': [round(c, 4) for c in g['color']], 'pos': enc('f', g['pos']),
                      'nrm': enc('f', g['nrm']), 'idx': enc(ifmt, g['idx']), 'i32': ifmt == 'I'})
    return parts

if __name__ == '__main__':
    src, out, names = sys.argv[1], sys.argv[2], sys.argv[3:]
    data = {n: convert(f'{src}/{n}.glb') for n in names}
    header = ('/* Kenney Nature Kit (2.1) 的部分模型，由 GLB 轉成純 JS 資料，供 models.js 的 FEYN.kenney() 使用。\n'
              ' * 原作者：Kenney (www.kenney.nl)，授權：CC0 1.0（見 client/web/KENNEY_LICENSE.txt）。\n'
              ' * 此檔為自動產生，請勿手動修改。 */\n')
    with open(out, 'w', encoding='utf-8') as f:
        f.write(header + 'window.FEYN_KENNEY_DATA = ' + json.dumps(data, separators=(',', ':')) + ';\n')
    print('wrote', out, sum(len(json.dumps(v)) for v in data.values()) // 1024, 'KB')
