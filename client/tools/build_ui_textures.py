"""產生介面用的材質（木板、羊皮紙、卡紙、撕邊遮罩），輸出到 client/web/assets/textures/ui/。

    python client/tools/build_ui_textures.py

- wood.jpg：Poly Haven old_planks_02（CC0）轉成橫向木板、調成暖色，可無縫拼接。
- wood_dark.jpg：同一張再壓暗，用在邊框與按鈕底座。
- paper.jpg：羊皮紙（大小塊的污漬、纖維、霉斑），可無縫拼接。
- card.jpg：卡紙（細顆粒＋亞麻紋），可無縫拼接。
- torn.png：紙張撕邊的遮罩（白色＝保留），拉伸到地圖的大小使用。
需要 numpy、Pillow。
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[1] / "web" / "assets" / "textures"
OUT = ROOT / "ui"
RNG = np.random.default_rng(20261205)


def periodic_noise(n, falloff, rng=RNG):
    """可無縫拼接的雜訊：白雜訊在頻域乘上 1/f^falloff 再轉回來（天生週期性）。回傳 0～1。"""
    f = np.fft.fftfreq(n)
    fx, fy = np.meshgrid(f, f)
    r = np.sqrt(fx * fx + fy * fy)
    r[0, 0] = 1
    spec = np.fft.fft2(rng.standard_normal((n, n))) / r ** falloff
    spec[0, 0] = 0
    a = np.real(np.fft.ifft2(spec))
    a -= a.min()
    return a / a.max()


def save(arr, name, quality=88):
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    path = OUT / name
    if name.endswith(".jpg"):
        img.save(path, quality=quality, optimize=True)
    else:
        img.save(path, optimize=True)
    print(path.relative_to(ROOT.parents[1]), img.size)


def wood():
    src = Image.open(ROOT / "pbr" / "old_planks_02_diff.jpg").convert("RGB").rotate(90, expand=True).resize((512, 512), Image.LANCZOS)
    a = np.asarray(src).astype(np.float32) / 255
    lum = a.mean(axis=2, keepdims=True)
    a = lum + (a - lum) * 1.6                      # 飽和一點
    a = (a - 0.5) * 1.25 + 0.5                    # 對比
    warm = np.array([1.18, 0.88, 0.62], np.float32)
    a = np.clip(a * warm * 0.95, 0, 1)
    save(a * 255, "wood.jpg")
    save(np.clip(a * np.array([0.62, 0.55, 0.5]), 0, 1) * 255, "wood_dark.jpg")


def paper():
    n = 512
    big = periodic_noise(n, 1.6)                   # 大塊的明暗
    mid = periodic_noise(n, 1.1)
    fine = periodic_noise(n, 0.3)                  # 細顆粒
    stains = np.clip((periodic_noise(n, 1.9) - 0.62) * 4, 0, 1)   # 幾塊水漬
    base = np.array([238, 222, 184], np.float32)
    dark = np.array([196, 160, 104], np.float32)
    k = 0.45 * big + 0.25 * mid + 0.12 * fine + 0.55 * stains
    k = np.clip((k - 0.25) / 0.9, 0, 1)[..., None]
    img = base * (1 - k) + dark * k
    # 纖維：短短的淺色或深色細線（包回邊界，保持可拼接）
    fib = np.zeros((n, n), np.float32)
    for _ in range(900):
        x, y = RNG.integers(0, n, 2)
        ang = RNG.uniform(0, np.pi)
        ln = RNG.integers(6, 22)
        v = RNG.choice([-1.0, 1.0]) * RNG.uniform(0.3, 1)
        for t in range(ln):
            fib[int(y + np.sin(ang) * t) % n, int(x + np.cos(ang) * t) % n] += v
    fib = np.asarray(Image.fromarray(((fib + 3) * 40).clip(0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.6))).astype(np.float32) / 40 - 3
    img += fib[..., None] * 7
    # 霉斑：幾個褐色小點
    for _ in range(26):
        x, y = RNG.integers(0, n, 2)
        r = RNG.uniform(1.5, 5)
        yy, xx = np.ogrid[:n, :n]
        dx = np.minimum(abs(xx - x), n - abs(xx - x))
        dy = np.minimum(abs(yy - y), n - abs(yy - y))
        m = np.exp(-(dx * dx + dy * dy) / (2 * r * r))[..., None]
        img = img * (1 - 0.28 * m) + np.array([150, 105, 60]) * 0.28 * m
    save(img, "paper.jpg")


def card():
    n = 256
    fine = periodic_noise(n, 0.15)
    soft = periodic_noise(n, 1.4)
    yy, xx = np.mgrid[:n, :n]
    linen = (np.sin(xx / n * 2 * np.pi * 64) * 0.5 + np.sin(yy / n * 2 * np.pi * 64) * 0.5) * 0.5 + 0.5
    k = 0.5 * fine + 0.3 * soft + 0.2 * linen
    base = np.array([252, 246, 230], np.float32)
    dark = np.array([226, 212, 182], np.float32)
    img = base * (1 - k[..., None] * 0.55) + dark * k[..., None] * 0.55
    save(img, "card.jpg", quality=90)


def torn():
    """撕邊遮罩：四邊不規則鋸齒＋幾個小缺口，邊緣有一點半透明（紙纖維）。"""
    w = h = 512
    yy, xx = np.mgrid[:h, :w].astype(np.float32)
    d = np.minimum(np.minimum(xx, w - 1 - xx), np.minimum(yy, h - 1 - yy))   # 到最近邊的距離
    rough = periodic_noise(w, 1.2) * 18 + periodic_noise(w, 0.5) * 6        # 沿邊的起伏
    edge = 10 + rough
    a = np.clip((d - edge) / 2.5, 0, 1)
    for _ in range(5):                                                     # 小缺口
        side = RNG.integers(0, 4)
        t = RNG.uniform(60, 450)
        cx, cy = [(t, 0), (w, t), (t, h), (0, t)][side]
        r = RNG.uniform(14, 28)
        m = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) < r + periodic_noise(w, 0.8)[..., ] * 6
        a[m] = 0
    a = np.asarray(Image.fromarray((a * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.8))).astype(np.float32)
    rgba = np.zeros((h, w, 4), np.float32)
    rgba[..., :3] = 255
    rgba[..., 3] = a
    save(rgba, "torn.png")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    wood()
    paper()
    card()
    torn()
