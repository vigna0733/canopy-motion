"""Build a blind vision probe set with known ground truth.

The images deliberately look like the reference (canopy, sky gaps, trunks) but
the motion is synthetic, so the correct answer is known exactly.

Ground truth is written OUTSIDE the workspace so a probing agent cannot read it
by accident.

Usage:
    python src/make_probe.py
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import cv2
import numpy as np


W, H = 1024, 576


def make_canopy(seed: int = 7) -> np.ndarray:
    """A stylised canopy with large, distinct sky holes.

    It is intentionally cleaner than a real canopy: the probe needs an
    unambiguous direction and countable echo copies, not photorealism.
    """
    rng = np.random.default_rng(seed)
    yy = np.linspace(0, 1, H, dtype=np.float32)[:, None]
    img = np.empty((H, W, 3), np.float32)
    img[..., 0] = 20 + 12 * (1 - yy)   # B
    img[..., 1] = 58 + 28 * (1 - yy)   # G
    img[..., 2] = 28 + 14 * (1 - yy)   # R

    canvas = np.clip(img, 0, 255).astype(np.uint8)

    # leaf masses, three depths
    palettes = [
        [(12, 34, 18), (18, 48, 24), (26, 62, 30)],
        [(22, 64, 30), (34, 88, 38), (48, 110, 46)],
        [(16, 46, 24), (28, 76, 34), (42, 102, 42)],
    ]
    for depth, count in enumerate([240, 160, 80]):
        pal = palettes[depth]
        for _ in range(count):
            cx = rng.uniform(-30, W + 30)
            cy = rng.uniform(-30, H + 30)
            axes = (int(rng.uniform(10, 34)), int(rng.uniform(5, 16)))
            rot = rng.uniform(0, 180)
            color = pal[int(rng.integers(0, len(pal)))]
            cv2.ellipse(canvas, (int(cx), int(cy)), axes, rot, 0, 360, color, -1, cv2.LINE_AA)

    canvas = cv2.GaussianBlur(canvas, (0, 0), 1.4)

    # distinct sky holes, soft-edged
    gap_layer = np.zeros((H, W), np.float32)
    gaps = []
    tries = 0
    while len(gaps) < 42 and tries < 2000:
        tries += 1
        gx, gy = rng.uniform(0, W), rng.uniform(0, H)
        gr = rng.uniform(9, 34)
        if any((gx - x) ** 2 + (gy - y) ** 2 < (gr + r + 8) ** 2 for x, y, r in gaps):
            continue
        gaps.append((gx, gy, gr))
        cv2.circle(gap_layer, (int(gx), int(gy)), int(gr), 1.0, -1, cv2.LINE_AA)
    gap_layer = cv2.GaussianBlur(gap_layer, (0, 0), 2.2)
    gap_layer = np.clip(gap_layer, 0, 1)[..., None]
    sky = np.array([238, 246, 252], np.float32)
    out = canvas.astype(np.float32) * (1 - 0.95 * gap_layer) + sky * (0.95 * gap_layer)

    # trunks, branches and glints are drawn on a uint8 canvas, then read back
    canvas = np.clip(out, 0, 255).astype(np.uint8)
    for x0, wdt in [(int(W * 0.14), 22), (int(W * 0.62), 15), (int(W * 0.88), 26)]:
        pts = np.array([[x0 + int(12 * math.sin(y / 80)), y] for y in range(-10, H + 10, 20)], np.int32)
        cv2.polylines(canvas, [pts], False, (22, 34, 26), wdt, cv2.LINE_AA)

    for _ in range(6):
        x0, y0 = rng.uniform(0, W), rng.uniform(0, H * 0.5)
        x1, y1 = x0 + rng.uniform(-160, 160), y0 + rng.uniform(60, 200)
        cv2.line(canvas, (int(x0), int(y0)), (int(x1), int(y1)), (24, 36, 28), int(rng.uniform(2, 5)), cv2.LINE_AA)

    for gx, gy, gr in gaps:
        for _ in range(int(rng.integers(0, 3))):
            ox, oy = rng.normal(0, gr * 0.45, 2)
            r = rng.uniform(1.5, 4.0)
            cv2.circle(canvas, (int(gx + ox), int(gy + oy)), int(r), (255, 255, 255), -1, cv2.LINE_AA)

    out = cv2.GaussianBlur(canvas.astype(np.float32) / 255.0, (0, 0), 0.8)
    noise = rng.normal(0, 0.006, out.shape).astype(np.float32)
    out = np.clip(out + noise, 0, 1)

    bright = np.clip((out - 0.82) / 0.18, 0, 1)
    bloom = cv2.GaussianBlur(bright, (0, 0), 8)
    out = np.clip(out + bloom * 0.30, 0, 1)
    return out


def directional_blur(img: np.ndarray, angle_deg: float, length_px: float) -> np.ndarray:
    n = max(16, int(round(length_px)))
    th = math.radians(angle_deg)
    dx, dy = math.cos(th), math.sin(th)
    acc = np.zeros_like(img, np.float32)
    for i in range(n):
        t = (i / (n - 1) - 0.5) * length_px
        m = np.float32([[1, 0, dx * t], [0, 1, dy * t]])
        acc += cv2.warpAffine(img, m, (img.shape[1], img.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return acc / n


def discrete_echo(img: np.ndarray, angle_deg: float, copies: int, spacing_px: float, decay: float = 0.88) -> np.ndarray:
    th = math.radians(angle_deg)
    dx, dy = math.cos(th), math.sin(th)
    acc = img.copy()
    for k in range(1, copies):
        t = k * spacing_px
        m = np.float32([[1, 0, dx * t], [0, 1, dy * t]])
        shifted = cv2.warpAffine(img, m, (img.shape[1], img.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        acc = np.maximum(acc, shifted * (decay ** k))
    acc = cv2.GaussianBlur(acc, (0, 0), 1.2)
    return np.clip(acc, 0, 1)


def color_cast(img: np.ndarray, b: float, g: float, r: float) -> np.ndarray:
    out = img.copy()
    out[..., 0] *= b
    out[..., 1] *= g
    out[..., 2] *= r
    return np.clip(out, 0, 1)


def bloom(img: np.ndarray, amount: float = 0.35) -> np.ndarray:
    bright = np.clip((img - 0.75) / 0.25, 0, 1)
    b = cv2.GaussianBlur(bright, (0, 0), 9)
    return np.clip(img + b * amount, 0, 1)


def imread(path: Path) -> np.ndarray | None:
    data = np.fromfile(str(path), dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


def save(img: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", np.clip(img * 255, 0, 255).astype(np.uint8))
    if not ok:
        raise RuntimeError(f"encode failed: {path}")
    buf.tofile(str(path))


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    out_dir = root / "artifacts" / "probe"
    out_dir.mkdir(parents=True, exist_ok=True)

    base = make_canopy(seed=7)
    save(bloom(directional_blur(base, 20, 48), 0.4), out_dir / "probe_a.png")

    save(bloom(discrete_echo(base, 15, 4, 30, 0.9), 0.35), out_dir / "probe_b.png")

    save(bloom(color_cast(directional_blur(base, 35, 32), 1.55, 1.08, 0.68), 0.35), out_dir / "probe_c.png")

    ref = imread(root / "refs" / "frames" / "full_120.png")
    if ref is None:
        raise SystemExit("missing refs/frames/full_120.png")
    ref = cv2.resize(ref, (W, H), interpolation=cv2.INTER_AREA)
    save(ref.astype(np.float32) / 255.0, out_dir / "probe_ref.png")

    key = {
        "a": {"angle": 20, "type": "continuous", "copies": None, "spacing": None, "color": "neutral", "blur_px": 48},
        "b": {"angle": 15, "type": "discrete_echo", "copies": 4, "spacing": 30, "color": "neutral"},
        "c": {"angle": 35, "type": "continuous", "copies": None, "spacing": None, "color": "cyan", "blur_px": 32},
        "ref": {"angle": 4, "type": "continuous", "copies": None, "spacing": None, "color": "cyan_highlights", "blur_px": 31},
    }
    key_path = Path(os.environ.get("TEMP", ".")) / "opencode" / "probe_key.json"
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text(json.dumps(key, indent=2), encoding="utf-8")

    print(json.dumps({"out_dir": str(out_dir), "key": str(key_path)}, indent=2))


if __name__ == "__main__":
    main()
