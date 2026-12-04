"""Fragment shuffle engine: sample patches, scatter them along rotation.

Exposes a small API used by the panel server:
    fragment_frame(image_path, spec, style, seed, params) -> BGR ndarray
    fragment_clip(image_path, spec, style, seed, seconds, params, out_dir) -> [Path]

`params` keys: density, size_scale, feather, defocus_scale, reshuffle.
`reshuffle`: 0 = one static layout (camera rotates through it);
             1 = rebuild the layout every unique frame (boiling);
             N = hold each layout for N unique frames, then reshuffle.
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

LAYERS = [
    dict(w=0.36, size=(50, 110), scale=(0.70, 1.00), defocus=6.0, alpha=0.92),
    dict(w=0.40, size=(60, 130), scale=(0.95, 1.30), defocus=2.0, alpha=1.0),
    dict(w=0.24, size=(80, 170), scale=(1.20, 1.70), defocus=0.0, alpha=1.0),
]


def imread_unicode(path: Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise SystemExit(f"cannot read {path}")
    return img


def cover_crop(bgr: np.ndarray, W: int, H: int, anchor: str = "top") -> np.ndarray:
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


def build_strip(img_lin: np.ndarray, Wp: int, Hp: int, K: int,
                rng: np.random.Generator, exposure_len: float,
                size_scale: float = 1.0, feather: float = 0.22,
                defocus_scale: float = 1.0) -> dict:
    base = cv2.GaussianBlur(img_lin, (0, 0), 7.0) * 0.55
    base = box_blur_u(base, exposure_len)

    canvases = [[np.zeros((Hp, Wp, 3), np.float32), np.zeros((Hp, Wp), np.float32)]
                for _ in LAYERS]

    weights = np.array([L["w"] for L in LAYERS], np.float64)
    weights /= weights.sum()
    h, w = img_lin.shape[:2]

    # detail-weighted sampling: prefer textured regions over flat sky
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
        fw = int(rng.uniform(*cfg["size"]) * rng.uniform(*cfg["scale"]) * size_scale)
        fh = int(fw * rng.uniform(0.72, 1.30))
        if fw < 16 or fh < 16:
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
        mask = patch_mask(fw, fh, feather=feather) * cfg["alpha"]
        dx = int(rng.integers(0, Wp)) - fw // 2
        dy = int(rng.integers(0, Hp)) - fh // 2
        blend_wrap(canvases[li][0], canvases[li][1], patch, mask, dx, dy, Hp, Wp)

    out_layers = []
    for (rgb, a), cfg in zip(canvases, LAYERS):
        sig = cfg["defocus"] * defocus_scale
        if sig > 0.2:
            rgb = cv2.GaussianBlur(rgb, (0, 0), sig)
            a = cv2.GaussianBlur(a, (0, 0), sig)
        rgb = box_blur_u(rgb, exposure_len)
        a = box_blur_u(a, exposure_len)
        out_layers.append((rgb, a))

    return {"Wp": Wp, "Hp": Hp, "base": base, "layers": out_layers}


def _geom(spec: dict, out_w: int, out_h: int, margin: float, travel_deg: float):
    fov = float(spec["scene"]["fov_deg"])
    cam = spec["camera"]
    expo = spec["exposure"]
    yaw_rad = float(cam["yaw_rate_deg_s"]) * math.pi / 180.0
    shutter = float(expo["shutter_s"])
    swath_deg = travel_deg + fov + margin
    Wp = max(64, int(round(swath_deg * out_w / fov)))
    swath_rad = math.radians(swath_deg)
    exposure_len = yaw_rad * shutter * (Wp / swath_rad) * 0.8
    az0 = -math.radians(fov) / 2 - math.radians(margin) / 2
    return Wp, out_h, swath_rad, az0, exposure_len


def _params(params: dict | None) -> dict:
    p = params or {}
    return {
        "density": float(p.get("density", 1.0)),
        "size_scale": float(p.get("size_scale", 1.0)),
        "feather": float(p.get("feather", 0.22)),
        "defocus_scale": float(p.get("defocus_scale", 1.0)),
        "reshuffle": int(p.get("reshuffle", 0)),
    }


def _prep(spec: dict, image_path: str, out_w: int, out_h: int):
    spec = json.loads(json.dumps(spec))
    spec["render"]["width"] = out_w
    spec["render"]["height"] = out_h
    spec["camera"]["pitch_deg"] = 0.0
    path = Path(image_path)
    if not path.is_absolute():
        path = ROOT / path
    bgr = cover_crop(imread_unicode(path), out_w, out_h, anchor="top")
    lin = srgb_to_linear(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0)
    return spec, bgr, lin


def fragment_frame(image_path: str, spec: dict, style: dict, seed: int,
                   params: dict | None = None) -> np.ndarray:
    p = _params(params)
    out_w = int(spec["render"]["width"])
    out_h = int(spec["render"]["height"])
    spec, _bgr, lin = _prep(spec, image_path, out_w, out_h)
    margin = 12.0
    Wp, Hp, swath_rad, az0, exposure_len = _geom(spec, out_w, out_h, margin, 0.0)
    K = max(160, int(Wp / 5 * p["density"]))
    rng = np.random.default_rng(seed)
    strip = build_strip(lin, Wp, Hp, K, rng, exposure_len,
                        p["size_scale"], p["feather"], p["defocus_scale"])
    strip.update({"fov": float(spec["scene"]["fov_deg"]),
                  "swath_rad": swath_rad, "az0": az0})
    img = sample_frame(strip, spec, 0.0) * style["exposure"]
    return post_process(spec, style, img, seed)


def fragment_clip(image_path: str, spec: dict, style: dict, seed: int, seconds: float,
                  params: dict | None, out_dir: Path) -> list[Path]:
    p = _params(params)
    out_w = int(spec["render"]["width"])
    out_h = int(spec["render"]["height"])
    spec, _bgr, lin = _prep(spec, image_path, out_w, out_h)
    margin = 12.0
    fov = float(spec["scene"]["fov_deg"])
    yaw = abs(float(spec["camera"]["yaw_rate_deg_s"]))
    unique_fps = float(spec["render"]["unique_fps"])
    n = max(2, int(round(seconds * unique_fps)))
    step_deg = yaw / unique_fps
    chunk = n if p["reshuffle"] <= 0 else max(1, min(p["reshuffle"], n))

    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("unique_*.png"):
        f.unlink()

    paths: list[Path] = []
    made = 0
    chunk_index = 0
    while made < n:
        length = min(chunk, n - made)
        travel_deg = step_deg * (length - 1)
        Wp, Hp, swath_rad, az0, exposure_len = _geom(spec, out_w, out_h, margin, travel_deg)
        K = max(160, int(Wp / 5 * p["density"]))
        rng = np.random.default_rng(seed + chunk_index * 7919)
        strip = build_strip(lin, Wp, Hp, K, rng, exposure_len,
                            p["size_scale"], p["feather"], p["defocus_scale"])
        strip.update({"fov": fov, "swath_rad": swath_rad, "az0": az0})
        step_rad = math.radians(step_deg)
        for j in range(length):
            img = sample_frame(strip, spec, step_rad * j) * style["exposure"]
            bgr = post_process(spec, style, img, seed + made)
            path = out_dir / f"unique_{made:03d}.png"
            ok, buf = cv2.imencode(".png", bgr)
            if not ok:
                raise RuntimeError("encode failed")
            buf.tofile(str(path))
            paths.append(path)
            made += 1
        chunk_index += 1
    return paths


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--preset", default="soft", choices=list(PANEL))
    ap.add_argument("--out", default="artifacts/preview/frag_still.png")
    ap.add_argument("--video", default=None)
    ap.add_argument("--seconds", type=float, default=2.0)
    ap.add_argument("--seed", type=int, default=20261204)
    ap.add_argument("--reshuffle", type=int, default=0)
    args = ap.parse_args()

    spec = json.loads((ROOT / "artifacts" / "02_spec.json").read_text(encoding="utf-8"))
    style = dict(PANEL[args.preset])
    style.update({"exposure": 1.0, "contrast": 0.40, "bloom": 0.35,
                  "vignette": 0.28, "grain": 0.04})
    params = dict(reshuffle=args.reshuffle)

    if args.video:
        out_video = ROOT / args.video
        seq_dir = out_video.parent / "frag_seq"
        paths = fragment_clip(args.image, spec, style, args.seed, args.seconds,
                              params, seq_dir)
        fps = int(spec["render"]["fps"])
        hold = int(spec["render"]["hold_frames"])
        hold_dir = seq_dir / "hold"
        if hold_dir.exists():
            shutil.rmtree(hold_dir)
        hold_dir.mkdir(parents=True, exist_ok=True)
        k = 0
        for p in paths:
            for _ in range(hold):
                shutil.copyfile(p, hold_dir / f"f_{k:04d}.png")
                k += 1
        out_video.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-framerate", str(fps), "-i", str(hold_dir / "f_%04d.png"),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
            "-movflags", "+faststart", str(out_video),
        ], check=True)
        print("wrote", out_video)
        return

    bgr = fragment_frame(args.image, spec, style, args.seed, params)
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", bgr)
    if not ok:
        raise RuntimeError("encode failed")
    buf.tofile(str(out))
    print("wrote", out)


if __name__ == "__main__":
    main()
