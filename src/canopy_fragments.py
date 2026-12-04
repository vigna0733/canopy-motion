"""Fragment shuffle: sample patches, scatter them along the rotation direction.

Idea: an arbitrary photo has the right *local* material but the wrong *global*
statistics. Break it into patches, randomly redistribute them across a wide
angular strip at random depths, then run the same rotational exposure + post
pipeline. This injects the missing "dense random scene + occlusion layers"
while keeping the source's color and texture.

Modes: still (one frame) or a short rotation video.

Usage:
    python src/canopy_fragments.py --image 256efb85030b4f4018adacf745cd98a7.jpg
    python src/canopy_fragments.py --image ... --seconds 2 --video artifacts/preview/frag.mp4
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np

from canopy_frame import srgb_to_linear
from canopy_rot import PANEL, box_blur_u, post_process, sample_frame

ROOT = Path(__file__).resolve().parents[1]


def imread_unicode(path: Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise SystemExit(f"cannot read {path}")
    return img


def cover_crop(bgr: np.ndarray, W: int, H: int, anchor: str = "center") -> np.ndarray:
    h, w = bgr.shape[:2]
    scale = max(W / w, H / h)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    img = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
    y0 = 0 if anchor == "top" else ((nh - H) // 2 if anchor == "center" else nh - H)
    x0 = (nw - W) // 2
    return img[y0:y0 + H, x0:x0 + W]


def patch_mask(fw: int, fh: int, feather: float) -> np.ndarray:
    m = np.zeros((fh, fw), np.float32)
    cv2.ellipse(m, (fw // 2, fh // 2), (max(1, fw // 2 - 1), max(1, fh // 2 - 1)),
                0, 0, 360, 1.0, -1, cv2.LINE_AA)
    s = max(1.5, min(fw, fh) * feather)
    return np.clip(cv2.GaussianBlur(m, (0, 0), s), 0, 1)


def blend_wrap(rgb: np.ndarray, a: np.ndarray, patch: np.ndarray, mask: np.ndarray,
               dx: int, dy: int, Hp: int, Wp: int) -> None:
    fh, fw = mask.shape
    for ox in (-Wp, 0, Wp):
        x0 = dx + ox
        sx0 = max(0, -x0)
        sx1 = min(fw, Wp - x0)
        if sx1 <= sx0:
            continue
        y0 = max(0, -dy)
        y1 = min(fh, Hp - dy)
        if y1 <= y0:
            continue
        dx0, dx1 = x0 + sx0, x0 + sx1
        dy0, dy1 = dy + y0, dy + y1
        m = mask[y0:y1, sx0:sx1]
        p = patch[y0:y1, sx0:sx1]
        rgb[dy0:dy1, dx0:dx1] = p * m[..., None] + rgb[dy0:dy1, dx0:dx1] * (1 - m[..., None])
        a[dy0:dy1, dx0:dx1] = m + a[dy0:dy1, dx0:dx1] * (1 - m)


LAYERS = [
    dict(w=0.36, size=(50, 110), scale=(0.70, 1.00), defocus=6.0, alpha=0.92),
    dict(w=0.40, size=(60, 130), scale=(0.95, 1.30), defocus=2.0, alpha=1.0),
    dict(w=0.24, size=(80, 170), scale=(1.20, 1.70), defocus=0.0, alpha=1.0),
]


def build_strip(img_lin: np.ndarray, Wp: int, Hp: int, K: int,
                rng: np.random.Generator, exposure_len: float) -> dict:
    base = cv2.GaussianBlur(img_lin, (0, 0), 7.0) * 0.55
    base = box_blur_u(base, exposure_len)

    canvases = []
    for _ in LAYERS:
        canvases.append([np.zeros((Hp, Wp, 3), np.float32), np.zeros((Hp, Wp), np.float32)])

    weights = np.array([L["w"] for L in LAYERS], np.float64)
    weights /= weights.sum()
    h, w = img_lin.shape[:2]

    # detail-weighted sampling: prefer textured regions (building, foliage, cloud
    # edges) over flat sky, so fragments carry structure instead of blank blue.
    g = img_lin.mean(axis=2)
    lap = np.abs(cv2.Laplacian(g, cv2.CV_32F))
    d = cv2.GaussianBlur(lap, (0, 0), 12.0) + 1e-3
    cdf = np.cumsum(d.ravel())
    cdf /= cdf[-1]

    def pick_center():
        idx = int(np.searchsorted(cdf, rng.random()))
        idx = min(idx, w * h - 1)
        return idx % w, idx // w

    for _ in range(K):
        li = int(rng.choice(len(LAYERS), p=weights))
        cfg = LAYERS[li]
        fw = int(rng.uniform(*cfg["size"]) * rng.uniform(*cfg["scale"]))
        fh = int(fw * rng.uniform(0.72, 1.30))
        if fw < 18 or fh < 18:
            continue
        cx, cy = pick_center()
        patch = cv2.getRectSubPix(img_lin, (fw, fh), (float(cx), float(cy)))
        patch = np.ascontiguousarray(patch)
        if rng.random() < 0.5:
            patch = np.fliplr(patch)
        if rng.random() < 0.5:
            patch = np.flipud(patch)
        ang = rng.uniform(-22.0, 22.0)
        if abs(ang) > 1.0:
            M = cv2.getRotationMatrix2D((fw / 2, fh / 2), ang, 1.0)
            patch = cv2.warpAffine(patch, M, (fw, fh), flags=cv2.INTER_LINEAR,
                                   borderMode=cv2.BORDER_REFLECT)
        patch = np.clip(patch * rng.uniform(0.80, 1.20), 0, None)
        mask = patch_mask(fw, fh, feather=0.22) * cfg["alpha"]
        dx = int(rng.integers(0, Wp)) - fw // 2
        dy = int(rng.integers(0, Hp)) - fh // 2
        blend_wrap(canvases[li][0], canvases[li][1], patch, mask, dx, dy, Hp, Wp)

    out_layers = []
    for (rgb, a), cfg in zip(canvases, LAYERS):
        if cfg["defocus"] > 0.2:
            rgb = cv2.GaussianBlur(rgb, (0, 0), cfg["defocus"])
            a = cv2.GaussianBlur(a, (0, 0), cfg["defocus"])
        rgb = box_blur_u(rgb, exposure_len)
        a = box_blur_u(a, exposure_len)
        out_layers.append((rgb, a))

    return {"Wp": Wp, "Hp": Hp, "base": base, "layers": out_layers}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--preset", default="soft", choices=list(PANEL))
    ap.add_argument("--out", default="artifacts/preview/frag_still.png")
    ap.add_argument("--video", default=None)
    ap.add_argument("--seconds", type=float, default=2.0)
    ap.add_argument("--seed", type=int, default=20261204)
    args = ap.parse_args()

    spec = json.loads((ROOT / "artifacts" / "02_spec.json").read_text(encoding="utf-8"))
    style = dict(PANEL[args.preset])
    style.update({"exposure": 1.0, "contrast": 0.40, "bloom": 0.35,
                  "vignette": 0.28, "grain": 0.04})
    spec["camera"]["pitch_deg"] = 0.0

    out_w = int(spec["render"]["width"])
    out_h = int(spec["render"]["height"])
    fov = float(spec["scene"]["fov_deg"])
    cam, expo = spec["camera"], spec["exposure"]
    yaw_rad = float(cam["yaw_rate_deg_s"]) * math.pi / 180.0
    shutter = float(expo["shutter_s"])
    unique_fps = float(spec["render"]["unique_fps"])
    margin = 12.0

    bgr = cover_crop(imread_unicode(Path(args.image)), out_w, out_h, anchor="top")
    lin = srgb_to_linear(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0)

    seconds = float(args.seconds) if args.video else 0.0
    travel_deg = abs(float(cam["yaw_rate_deg_s"])) * seconds
    swath_deg = travel_deg + fov + margin
    px_per_deg = out_w / fov
    Wp = int(round(swath_deg * px_per_deg))
    Hp = out_h
    swath_rad = math.radians(swath_deg)
    az0 = -math.radians(fov) / 2 - math.radians(margin) / 2
    exposure_len = yaw_rad * shutter * (Wp / swath_rad) * 0.8
    K = max(160, int(Wp / 5))

    rng = np.random.default_rng(args.seed)
    strip = build_strip(lin, Wp, Hp, K, rng, exposure_len)
    strip.update({"fov": fov, "swath_rad": swath_rad, "az0": az0})

    out_dir = ROOT / "artifacts" / "preview"

    if not args.video:
        img = sample_frame(strip, spec, 0.0) * style["exposure"]
        bgr_out = post_process(spec, style, img, args.seed)
        p = ROOT / args.out
        p.parent.mkdir(parents=True, exist_ok=True)
        ok, buf = cv2.imencode(".png", bgr_out)
        if not ok:
            raise RuntimeError("encode failed")
        buf.tofile(str(p))
        print("wrote", p)
        return

    # motion: sweep the camera through the strip
    n = max(2, int(round(seconds * unique_fps)))
    step = math.radians(float(cam["yaw_rate_deg_s"])) / unique_fps
    seq_dir = out_dir / "frag_seq"
    if seq_dir.exists():
        shutil.rmtree(seq_dir)
    seq_dir.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        img = sample_frame(strip, spec, step * i) * style["exposure"]
        frame = post_process(spec, style, img, args.seed + i)
        ok, buf = cv2.imencode(".png", frame)
        buf.tofile(str(seq_dir / f"unique_{i:03d}.png"))
        print(f"frame {i + 1}/{n}")

    fps = int(spec["render"]["fps"])
    hold = int(spec["render"]["hold_frames"])
    hold_dir = seq_dir / "hold"
    hold_dir.mkdir(parents=True, exist_ok=True)
    k = 0
    for i in range(n):
        for _ in range(hold):
            shutil.copyfile(seq_dir / f"unique_{i:03d}.png", hold_dir / f"f_{k:04d}.png")
            k += 1
    out_video = ROOT / args.video
    out_video.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-framerate", str(fps), "-i", str(hold_dir / "f_%04d.png"),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
        "-movflags", "+faststart", str(out_video),
    ], check=True)
    print("wrote", out_video)


if __name__ == "__main__":
    main()
