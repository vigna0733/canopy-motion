"""True rotational render of the canopy shot (quality engine).

The reference is a rotating (yaw) shot, not a lateral pan. This module builds a
wide *equirectangular* strip (angle proportional to x) with the exact leaf /
gap / colour pipeline that produced the approved previews, then samples it with
the rotation mapping `u = yaw + atan((x-cx)/f)`. That gives real rotation:
`sec^2` edge stretching, no depth parallax, and the camera roll applied in
screen space afterwards.

Exposure is a constant blur along the angular axis (box filter in strip-u), so
it is baked once per layer. Rolling shutter is folded into the per-row azimuth.

Usage:
    python src/canopy_rot.py --preset soft --out artifacts/preview/rot_frame.png
    python src/canopy_rot.py --preset soft --video artifacts/preview/rot.mp4 --seconds 8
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

from canopy_frame import (
    bloom, chromatic_aberration, contrast_curve, defocus, draw_leaf_layer,
    erase_gaps, gap_mask, linear_to_srgb, make_gaps, make_sky, make_understory,
    srgb_to_linear,
)

PANEL = {
    "soft": dict(hue=110, hue_spread=12, sat=0.62, density=1.0, defocus_mul=1.5,
                 exposure=1.65, contrast=0.56, bloom=0.72, grain=0.050, vignette=0.30,
                 gap_scale=1.55),
    "dark": dict(hue=114, hue_spread=10, sat=0.66, density=0.95, defocus_mul=1.6,
                 exposure=1.45, contrast=0.62, bloom=0.48, grain=0.055, vignette=0.36,
                 gap_scale=1.4),
    "crisp": dict(hue=108, hue_spread=14, sat=0.60, density=1.5, defocus_mul=0.4,
                  exposure=1.62, contrast=0.52, bloom=0.35, grain=0.050, vignette=0.28,
                  gap_scale=1.3),
    "teal": dict(hue=128, hue_spread=14, sat=0.58, density=1.0, defocus_mul=1.0,
                 exposure=1.55, contrast=0.54, bloom=0.50, grain=0.050, vignette=0.34,
                 gap_scale=1.5),
    "warm": dict(hue=96, hue_spread=14, sat=0.66, density=1.0, defocus_mul=1.0,
                 exposure=1.66, contrast=0.50, bloom=0.55, grain=0.045, vignette=0.26,
                 gap_scale=1.5),
}


def box_blur_u(img: np.ndarray, length: float) -> np.ndarray:
    """Horizontal box filter (exposure along the angular axis), reflect border."""
    k = int(round(length))
    if k < 2:
        return img
    if k % 2 == 0:
        k += 1
    k = min(k, 401)
    return cv2.blur(img, (k, 1), borderType=cv2.BORDER_REFLECT)


def build_strip(spec: dict, style: dict, seed: int, swath_deg: float) -> dict:
    """Bake the wide equirectangular strip: base + 3 premultiplied blur layers."""
    out_w = int(spec["render"]["width"])
    out_h = int(spec["render"]["height"])
    fov = float(spec["scene"]["fov_deg"])
    px_per_deg = (out_w / fov) * 1.25          # slight supersample for crispness
    Wp = int(round(swath_deg * px_per_deg))
    Hp = out_h
    rng = np.random.default_rng(seed)

    cam, expo = spec["camera"], spec["exposure"]
    yaw_rad = float(cam["yaw_rate_deg_s"]) * math.pi / 180.0
    shutter = float(expo["shutter_s"])
    swath_rad = math.radians(swath_deg)
    swath_px_per_rad = Wp / swath_rad
    exposure_len = yaw_rad * shutter * swath_px_per_rad   # px along strip-u

    sx = Wp / out_w
    sat = style["sat"]
    hue = style["hue"]
    hue_spread = style["hue_spread"]
    dm = style["defocus_mul"]

    gaps = make_gaps(Wp, Hp, rng)
    gs = float(style.get("gap_scale", 1.0))
    if abs(gs - 1.0) > 1e-3:
        gaps = [(gx, gy, gr * gs) for (gx, gy, gr) in gaps]
    gmask = gap_mask(Wp, Hp, gaps, rng)

    sky = srgb_to_linear(make_sky(Wp, Hp, rng))
    sky = sky * (1.0 + 0.05 * rng.normal(0, 1, sky.shape).astype(np.float32))
    sky = np.clip(sky, 0, None) * 2.8
    under = make_understory(Wp, Hp, rng)
    base = under * (1 - gmask[..., None]) + sky * gmask[..., None]
    base = box_blur_u(base, exposure_len)

    layers = []

    # far: half-res tiny leaves, heavy defocus
    hw, hh = max(2, Wp // 2), max(2, Hp // 2)
    far = draw_leaf_layer(hw, hh, rng, int(9000 * sx * style["density"]), (1.0, 2.8),
                          (0.35, 0.75), (hue - 8, hue + hue_spread), sat, (0.14, 0.42),
                          gaps, trunk=False, skip_gaps=False, twigs=30, horiz_branches=1)
    far = cv2.resize(far, (Wp, Hp), interpolation=cv2.INTER_LINEAR)
    far = erase_gaps(far, gmask)
    far[..., 3] = np.clip(far[..., 3], 0, 1)
    far = defocus(far, 5.0 * dm)
    layers.append(far)

    # mid: bulk of the texture
    mid = draw_leaf_layer(Wp, Hp, rng, int(11000 * sx * style["density"]), (2.5, 6.5),
                          (0.32, 0.70), (hue - 8, hue + hue_spread + 2), sat, (0.20, 0.62),
                          gaps, trunk=False, skip_gaps=True, twigs=int(90 * sx),
                          horiz_branches=2)
    mid = erase_gaps(mid, gmask)
    mid = defocus(mid, 1.0 * dm)
    layers.append(mid)

    # near: in front of the sky, breaks the openings; trunks live here
    near = draw_leaf_layer(Wp, Hp, rng, int(1800 * sx * style["density"]), (6, 16),
                           (0.24, 0.50), (hue - 6, hue + hue_spread + 2), sat, (0.20, 0.66),
                           gaps, trunk=True, skip_gaps=False, twigs=int(70 * sx),
                           horiz_branches=2, scale=1.4)
    layers.append(near)

    out_layers = []
    for layer in layers:
        layer[..., :3] *= layer[..., 3:4]           # premultiply
        layer[..., :3] = box_blur_u(layer[..., :3], exposure_len)
        layer[..., 3] = box_blur_u(layer[..., 3], exposure_len)
        out_layers.append((layer[..., :3], layer[..., 3]))

    return {
        "Wp": Wp, "Hp": Hp, "base": base, "layers": out_layers,
        "fov": fov, "swath_rad": swath_rad,
    }


def sample_frame(strip: dict, spec: dict, yaw_center: float) -> np.ndarray:
    """Sample one output frame from the strip using the rotation mapping.

    Includes a real camera pitch: rays are rotated up about the camera x-axis,
    then projected to azimuth (strip-u) and elevation (strip-v). That is what
    turns a pure horizontal yaw into the reference's weak arc — flow direction
    and per-row speed both vary across the frame.
    """
    out_w = int(spec["render"]["width"])
    out_h = int(spec["render"]["height"])
    Wp, Hp, fov = strip["Wp"], strip["Hp"], strip["fov"]
    swath_rad = strip["swath_rad"]

    cam, expo = spec["camera"], spec["exposure"]
    yaw_rad = float(cam["yaw_rate_deg_s"]) * math.pi / 180.0
    tu = 1.0 / float(spec["render"]["unique_fps"])
    rs_rad = yaw_rad * float(expo["rolling_shutter"]) * tu
    pitch = math.radians(float(cam.get("pitch_deg", 0.0)))

    f = (out_w / 2) / math.tan(math.radians(fov) / 2)
    x = np.arange(out_w, dtype=np.float32)
    y = np.arange(out_h, dtype=np.float32)
    Xc = ((x - out_w / 2) / f)[None, :]                       # (1,W)
    Yc = (-(y - out_h / 2) / f)[:, None]                      # (H,1)  up positive
    Zc = 1.0

    # pitch about camera x (look up)
    cp, sp = math.cos(pitch), math.sin(pitch)
    Xp = np.broadcast_to(Xc, (out_h, out_w))
    Yp = cp * Yc + sp * Zc
    Zp = -sp * Yc + cp * Zc
    Yp = np.broadcast_to(Yp, (out_h, out_w))
    Zp = np.broadcast_to(Zp, (out_h, out_w))

    elev = np.arctan2(Yp, np.hypot(Xp, Zp))
    az_cam = np.arctan2(Xp, Zp)

    q = (y / out_h - 0.5)[:, None]
    az = yaw_center + az_cam + rs_rad * q                     # (H,W)

    az0 = strip["az0"]
    map_x = ((az - az0) / swath_rad * Wp).astype(np.float32)

    vfov = 2.0 * math.atan((out_h / 2) / f)
    elev_span = vfov + math.radians(10.0)
    elev0 = pitch - elev_span / 2.0
    map_y = ((elev - elev0) / elev_span * Hp).astype(np.float32)

    out = cv2.remap(strip["base"], map_x, map_y, cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_REFLECT)
    for rgb, a in strip["layers"]:
        rs = cv2.remap(rgb, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        as_ = cv2.remap(a, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        out = rs + out * (1.0 - as_[..., None])
    return out


def post_process(spec: dict, style: dict, img: np.ndarray, frame_seed: int) -> np.ndarray:
    out_h, out_w = img.shape[:2]
    post = spec["post"]
    cam = spec["camera"]

    # camera roll in screen space
    roll = float(cam["roll_deg"])
    if abs(roll) > 1e-3:
        m = cv2.getRotationMatrix2D((out_w / 2, out_h / 2), roll, 1.0)
        img = cv2.warpAffine(img, m, (out_w, out_h), flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_REFLECT)

    lum = img @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    mask = np.clip((lum - 1.1) / 1.2, 0, 1)[..., None]
    tint = np.array(post["highlight_tint"], np.float32)
    img = img * (1 - 0.18 * mask) + tint[None, None, :] * mask * 0.55

    yy, xx = np.mgrid[0:out_h, 0:out_w].astype(np.float32)
    r2 = ((xx - out_w / 2) / (out_w / 2)) ** 2 + ((yy - out_h / 2) / (out_h / 2)) ** 2
    img = img * (1.0 - style["vignette"] * np.clip(r2, 0, 1))[..., None]

    img = bloom(img, style["bloom"], threshold=0.98)
    img = chromatic_aberration(img, float(post["ca_px"]))

    img = linear_to_srgb(np.clip(img, 0, 1))
    img = contrast_curve(img, style["contrast"])
    grng = np.random.default_rng(frame_seed + 991)
    img = img + grng.normal(0, style["grain"] * 0.14, img.shape).astype(np.float32)
    return (np.clip(img, 0, 1)[..., ::-1] * 255).astype(np.uint8)


def resolve_spec(preset: str, params_path: str | None, root: Path) -> tuple[dict, dict]:
    spec = json.loads((root / "artifacts" / "02_spec.json").read_text(encoding="utf-8"))
    style = dict(PANEL[preset])
    if params_path:
        over = json.loads(Path(params_path).read_text(encoding="utf-8"))
        spec.update(over.get("spec", {}))
        style.update(over.get("style", {}))
    return spec, style


def render_sequence(spec: dict, style: dict, seed: int, seconds: float,
                    out_dir: Path, exposure: float | None) -> list[Path]:
    cam = spec["camera"]
    fov = float(spec["scene"]["fov_deg"])
    yaw_deg = float(cam["yaw_rate_deg_s"])
    travel = abs(yaw_deg) * seconds
    margin = 10.0
    swath_deg = travel + fov + margin
    if yaw_deg < 0:
        # rotating the other way: just mirror the yaw sign in sampling
        pass

    strip = build_strip(spec, style, seed, swath_deg)
    fov_rad = math.radians(fov)
    margin_rad = math.radians(margin)
    # strip begins half a margin before the first left edge
    strip["az0"] = -fov_rad / 2 - margin_rad / 2

    unique_fps = float(spec["render"]["unique_fps"])
    hold = int(spec["render"]["hold_frames"])
    n_unique = int(round(seconds * unique_fps))
    yaw0 = 0.0
    step = math.radians(yaw_deg) / unique_fps

    out_dir.mkdir(parents=True, exist_ok=True)
    for f in sorted(out_dir.glob("unique_*.png")):
        f.unlink()

    paths: list[Path] = []
    for i in range(n_unique):
        yaw_center = yaw0 + step * i
        img = sample_frame(strip, spec, yaw_center)
        if exposure is not None:
            img = img * exposure
        bgr = post_process(spec, style, img, seed + i)
        p = out_dir / f"unique_{i:03d}.png"
        ok, buf = cv2.imencode(".png", bgr)
        if not ok:
            raise RuntimeError("encode failed")
        buf.tofile(str(p))
        paths.append(p)
        print(f"frame {i + 1}/{n_unique}")

    # expand to container fps with hold, then encode
    fps = int(spec["render"]["fps"])
    hold_dir = out_dir / "hold"
    if hold_dir.exists():
        shutil.rmtree(hold_dir)
    hold_dir.mkdir(parents=True, exist_ok=True)
    k = 0
    for p in paths:
        for _ in range(hold):
            shutil.copyfile(p, hold_dir / f"f_{k:04d}.png")
            k += 1
    return paths


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", default="soft", choices=list(PANEL))
    ap.add_argument("--params", default=None, help="JSON with spec/style overrides")
    ap.add_argument("--out", default="artifacts/preview/rot_frame.png")
    ap.add_argument("--video", default=None, help="output mp4 path (renders a sequence)")
    ap.add_argument("--seconds", type=float, default=8.0)
    ap.add_argument("--seed", type=int, default=20261203)
    ap.add_argument("--exposure", type=float, default=None)
    args = ap.parse_args()

    root = Path(__file__).resolve().parents[1]
    spec, style = resolve_spec(args.preset, args.params, root)
    exposure = args.exposure if args.exposure is not None else style["exposure"]

    if args.video:
        out_video = root / args.video
        seq_dir = out_video.parent / "rot_seq"
        render_sequence(spec, style, args.seed, args.seconds, seq_dir, exposure)
        hold_dir = seq_dir / "hold"
        fps = int(spec["render"]["fps"])
        out_video.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-framerate", str(fps), "-i", str(hold_dir / "f_%04d.png"),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
            "-movflags", "+faststart", str(out_video),
        ], check=True)
        print(json.dumps({"video": str(out_video), "seconds": args.seconds,
                          "preset": args.preset}, indent=2))
        return

    # single frame: build a strip just wide enough for one view
    fov = float(spec["scene"]["fov_deg"])
    strip = build_strip(spec, style, args.seed, fov + 12.0)
    strip["az0"] = -math.radians(fov) / 2 - math.radians(6.0)
    img = sample_frame(strip, spec, 0.0)
    if exposure is not None:
        img = img * exposure
    bgr = post_process(spec, style, img, args.seed)

    out = root / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", bgr)
    if not ok:
        raise RuntimeError("encode failed")
    buf.tofile(str(out))
    print(json.dumps({"out": str(out), "size": [bgr.shape[1], bgr.shape[0]],
                      "preset": args.preset}, indent=2))


if __name__ == "__main__":
    main()
