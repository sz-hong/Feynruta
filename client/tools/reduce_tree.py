"""把 Poly Haven 的樹（葉子是幾十萬片小網格）改成遊戲用的葉片卡：每片葉子換成一個四邊形，只留一部分並放大。

    python client/tools/reduce_tree.py <輸入.gltf> <輸出.gltf> <保留葉片數> <樹幹樹枝的三角形數> [放大倍率係數] [--sprites]

--sprites：針葉樹用。葉子貼圖是一張「枝條拼圖」，改成從 alpha 切出每一束枝條，沿著原本的小枝貼卡片。

- 葉子的材質：名稱含 leaves、leaf、twig（不含 branch）。每片葉子＝一個連通的網格；
  取主成分平面做成四邊形，UV 用最小平方法擬合（葉形仍由貼圖的 alpha 決定）。
- 隨機保留 N 片，每片放大 sqrt(全部/N) × 係數，讓樹冠一樣茂密。
- 其他材質（樹幹、樹枝）用 fast-simplification 簡化到指定的三角形數（照各部分原本的面數分配）。
- 只留 POSITION、NORMAL 與材質用到的那組 UV（有些樹枝材質用 TEXCOORD_1），一律輸出成 TEXCOORD_0；輸出新的 .gltf + .bin（貼圖路徑不變，放在同一個資料夾）。
由 pack_polyhaven.py 呼叫；需要 numpy、scipy、fast-simplification。
"""
import json
import struct
import sys
from pathlib import Path

import fast_simplification
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

COMP = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
FOLIAGE = ("leaves", "leaf", "twig")


def read_accessor(j, bins, i):
    a = j["accessors"][i]
    bv = j["bufferViews"][a["bufferView"]]
    dt = np.dtype(COMP[a["componentType"]])
    n = NCOMP[a["type"]]
    stride = bv.get("byteStride", dt.itemsize * n)
    off = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    buf = bins[bv["buffer"]]
    arr = np.ndarray((a["count"], n), dtype=dt, buffer=buf, offset=off, strides=(stride, dt.itemsize))
    return arr.copy().reshape(-1) if n == 1 else arr.copy()


def is_foliage(name):
    n = name.lower()
    return any(k in n for k in FOLIAGE) and "branch" not in n


def leaf_cards(P, N, U, I, keep, factor, rng):
    ncomp, label = components(P, I)
    order = np.argsort(label, kind="stable")
    starts = np.searchsorted(label[order], np.arange(ncomp + 1))
    pick = rng.choice(ncomp, size=min(keep, ncomp), replace=False)
    scale = max(1.0, np.sqrt(ncomp / len(pick)) * factor)
    oP, oN, oU = [], [], []
    for c in pick:
        vid = order[starts[c]:starts[c + 1]]
        if len(vid) < 3:
            continue
        p, u = P[vid].astype(np.float64), U[vid].astype(np.float64)
        ctr = p.mean(0)
        q = p - ctr
        _, s, vt = np.linalg.svd(q, full_matrices=False)
        e1, e2 = vt[0], vt[1]
        a1, a2 = q @ e1, q @ e2
        # UV 的仿射擬合：u = [a1 a2 1] · M
        A = np.column_stack([a1, a2, np.ones(len(vid))])
        M, *_ = np.linalg.lstsq(A, u, rcond=None)
        lo1, hi1, lo2, hi2 = a1.min(), a1.max(), a2.min(), a2.max()
        corners2 = np.array([[lo1, lo2], [hi1, lo2], [hi1, hi2], [lo1, hi2]])
        uv = np.column_stack([corners2, np.ones(4)]) @ M
        nrm = N[vid].astype(np.float64).mean(0)
        nn = np.cross(e1, e2)
        if nrm @ nn < 0:
            nn = -nn
        nn /= np.linalg.norm(nn) + 1e-9
        pos = ctr + (corners2[:, :1] * e1 + corners2[:, 1:] * e2) * scale
        oP.append(pos); oU.append(uv); oN.append(np.tile(nn, (4, 1)))
    k = len(oP)
    base = (np.arange(k) * 4)[:, None]
    idx = (base + np.array([0, 1, 2, 0, 2, 3])).reshape(-1)
    return (np.concatenate(oP).astype(np.float32), np.concatenate(oN).astype(np.float32),
            np.concatenate(oU).astype(np.float32), idx.astype(np.uint32), ncomp, scale)


def components(P, I):
    tris = I.reshape(-1, 3)
    e = np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]]])
    g = coo_matrix((np.ones(len(e), np.int8), (e[:, 0], e[:, 1])), shape=(len(P), len(P)))
    return connected_components(g, directed=False)


def prune_twigs(P, N, U, I, rel=0.12):
    """拿掉很小的細枝（各自獨立的小網格，大多被葉子擋住），簡化才降得下來。"""
    ncomp, label = components(P, I)
    if ncomp < 20:
        return P, N, U, I
    lo = np.full((ncomp, 3), np.inf); hi = np.full((ncomp, 3), -np.inf)
    np.minimum.at(lo, label, P); np.maximum.at(hi, label, P)
    size = np.linalg.norm(hi - lo, axis=1)
    keepc = size >= size.max() * rel
    tris = I.reshape(-1, 3)
    tris = tris[keepc[label[tris[:, 0]]]]
    used = np.unique(tris)
    remap = np.full(len(P), -1, np.int64); remap[used] = np.arange(len(used))
    return P[used], N[used], U[used], remap[tris].reshape(-1).astype(np.uint32)


def simplify_part(P, N, U, I, target):
    tris = I.reshape(-1, 3).astype(np.int64)
    if target >= len(tris):
        return P, N, U, I
    _, _, coll = fast_simplification.simplify(P.astype(np.float64), tris, target_count=int(target), return_collapses=True)
    P2, T2, mapping = fast_simplification.replay_simplification(P.astype(np.float32), tris.astype(np.int32), coll)
    N2 = np.zeros((len(P2), 3), np.float32); U2 = np.zeros((len(P2), 2), np.float32)
    N2[mapping] = N; U2[mapping] = U
    N2 /= np.linalg.norm(N2, axis=1, keepdims=True) + 1e-9
    return P2.astype(np.float32), N2, U2, T2.reshape(-1).astype(np.uint32)


def find_sprites(alpha_path, min_frac=0.004):
    """針葉樹的葉子貼圖是一張拼圖（好幾束枝條）：用 alpha 找出每一束的範圍（UV，v 往下）。"""
    from PIL import Image
    from scipy import ndimage
    a = np.asarray(Image.open(alpha_path).convert("L").resize((256, 256))) > 128
    lab, n = ndimage.label(ndimage.binary_dilation(a, iterations=2))
    out = []
    for sl in ndimage.find_objects(lab):
        h, w = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
        if h * w < min_frac * a.size or h < w * 0.8 or h > 0.7 * a.shape[0]:   # 太小、橫躺或整條的（樹皮條）不要
            continue
        out.append((sl[1].start / 256, sl[0].start / 256, sl[1].stop / 256, sl[0].stop / 256))
    return out


def sprite_cards(P, N, U, I, keep, factor, rng, sprites, trunk_xz):
    """每張卡片＝一束枝條：中心在原本的小枝上，長軸順著小枝、朝外，大小 × factor。"""
    ncomp, label = components(P, I)
    order = np.argsort(label, kind="stable")
    starts = np.searchsorted(label[order], np.arange(ncomp + 1))
    pick = rng.choice(ncomp, size=min(keep, ncomp), replace=False)
    oP, oN, oU = [], [], []
    for c in pick:
        vid = order[starts[c]:starts[c + 1]]
        if len(vid) < 3:
            continue
        p = P[vid].astype(np.float64)
        ctr = p.mean(0)
        _, sv, vt = np.linalg.svd(p - ctr, full_matrices=False)
        e1 = vt[0]
        out = np.array([ctr[0] - trunk_xz[0], 0.0, ctr[2] - trunk_xz[1]])
        if e1 @ out < 0:
            e1 = -e1
        e2 = np.cross(e1, np.array([0.0, 1.0, 0.0]))
        if np.linalg.norm(e2) < 1e-3:
            e2 = vt[1]
        e2 /= np.linalg.norm(e2)
        e2 = e2 * np.cos(rng.uniform(-0.6, 0.6)) + np.cross(e1, e2) * np.sin(rng.uniform(-0.6, 0.6))
        u0, v0, u1, v1 = sprites[rng.integers(len(sprites))]
        L = (np.ptp(p @ vt[0]) + 1e-3) * factor
        Wd = L * (u1 - u0) / (v1 - v0)
        base = ctr - e1 * L * 0.35
        pos = np.array([base - e2 * Wd / 2, base + e2 * Wd / 2, base + e1 * L + e2 * Wd / 2, base + e1 * L - e2 * Wd / 2])
        uv = np.array([[u0, v1], [u1, v1], [u1, v0], [u0, v0]])
        nn = np.cross(e2, e1); nn /= np.linalg.norm(nn) + 1e-9
        if nn[1] < 0:
            nn = -nn
        oP.append(pos); oU.append(uv); oN.append(np.tile(nn, (4, 1)))
    k = len(oP)
    idx = ((np.arange(k) * 4)[:, None] + np.array([0, 1, 2, 0, 2, 3])).reshape(-1)
    return (np.concatenate(oP).astype(np.float32), np.concatenate(oN).astype(np.float32),
            np.concatenate(oU).astype(np.float32), idx.astype(np.uint32), ncomp, factor)


def uv_set(mat):
    """材質的貼圖用哪一組 UV（以顏色貼圖為準）。"""
    pbr = mat.get("pbrMetallicRoughness", {})
    for t in (pbr.get("baseColorTexture"), mat.get("normalTexture"), pbr.get("metallicRoughnessTexture")):
        if t:
            return t.get("texCoord", 0)
    return 0


def texture_infos(x):
    if isinstance(x, dict):
        if "index" in x and isinstance(x["index"], int):
            yield x
        for v in x.values():
            yield from texture_infos(v)


def main(src, dst, keep, bark_tris, factor=0.6, seed=7, sprite_mode=False):
    src, dst = Path(src), Path(dst)
    j = json.load(open(src))
    bins = [(src.parent / b["uri"]).read_bytes() for b in j["buffers"]]
    rng = np.random.default_rng(seed)
    out = bytearray()
    views, accs = [], []

    def add(arr, target, typ, minmax=False):
        nonlocal out
        while len(out) % 4:
            out += b"\0"
        views.append({"buffer": 0, "byteOffset": len(out), "byteLength": arr.nbytes, "target": target})
        out += arr.tobytes()
        a = {"bufferView": len(views) - 1, "componentType": 5126 if arr.dtype == np.float32 else 5125,
             "count": len(arr), "type": typ}
        if minmax:
            a["min"] = arr.min(0).tolist(); a["max"] = arr.max(0).tolist()
        accs.append(a)
        return len(accs) - 1

    total_leaf = 0
    n_bark = sum(1 for m in j["meshes"] for pr in m["primitives"] if not is_foliage(j["materials"][pr["material"]]["name"]))
    for m in j["meshes"]:
        for pr in m["primitives"]:
            at = pr["attributes"]
            P = read_accessor(j, bins, at["POSITION"]).astype(np.float32)
            N = read_accessor(j, bins, at["NORMAL"]).astype(np.float32)
            uv = f"TEXCOORD_{uv_set(j['materials'][pr['material']])}"
            U = read_accessor(j, bins, at[uv]).astype(np.float32) if uv in at else np.zeros((len(P), 2), np.float32)
            I = read_accessor(j, bins, pr["indices"]).astype(np.uint32)
            mname = j["materials"][pr["material"]]["name"]
            if is_foliage(mname) and sprite_mode:
                mat = j["materials"][pr["material"]]
                img = j["images"][j["textures"][mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]]["source"]]
                alpha = src.parent / "alpha" / Path(img["uri"]).name.replace("_diff_1k.jpg", "_alpha_1k.jpg")
                sprites = find_sprites(alpha)
                print(f"  {mname}: 貼圖裡有 {len(sprites)} 束枝條")
                P, N, U, I, ncomp, scale = sprite_cards(P, N, U, I, keep, factor, rng, sprites, (P[:, 0].mean(), P[:, 2].mean()))
                total_leaf += len(I) // 3
                print(f"  {mname}: {ncomp} 段小枝 → {len(I) // 6} 張枝條卡")
            elif is_foliage(mname):
                P, N, U, I, ncomp, scale = leaf_cards(P, N, U, I, keep, factor, rng)
                total_leaf += len(I) // 3
                print(f"  {mname}: {ncomp} 片葉子 → 留 {len(I) // 6} 片，放大 {scale:.1f} 倍")
            else:
                n0 = len(I) // 3
                target = bark_tris / max(n_bark, 1)
                src_part = (P, N, U, I)
                for rel in (0.0, 0.12, 0.2, 0.3, 0.45, 0.6):    # 降不下來就逐步拿掉更多細枝
                    part = prune_twigs(*src_part, rel=rel) if rel else src_part
                    P, N, U, I = simplify_part(*part, target)
                    if len(I) // 3 <= target * 1.5:
                        break
                print(f"  {mname}: {n0} → {len(I) // 3} 面")
            pr["attributes"] = {"POSITION": add(P, 34962, "VEC3", True), "NORMAL": add(N, 34962, "VEC3"),
                                "TEXCOORD_0": add(U, 34962, "VEC2")}
            pr["indices"] = add(I, 34963, "SCALAR")
            pr.pop("targets", None)
    for mat in j["materials"]:          # 輸出只有一組 UV
        for t in texture_infos(mat):
            t.pop("texCoord", None)
    j["accessors"], j["bufferViews"] = accs, views
    j["buffers"] = [{"uri": dst.stem + ".bin", "byteLength": len(out)}]
    dst.with_suffix(".bin").write_bytes(bytes(out))
    json.dump(j, open(dst, "w"))
    return total_leaf


if __name__ == "__main__":
    if len(sys.argv) < 5:
        sys.exit(__doc__)
    args = [a for a in sys.argv[1:] if a != "--sprites"]
    main(args[0], args[1], int(args[2]), int(args[3]), float(args[4]) if len(args) > 4 else 0.6,
         sprite_mode="--sprites" in sys.argv)
