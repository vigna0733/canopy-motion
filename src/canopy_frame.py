"""Render a single preview frame from the S3 design.

Visual proof before committing to the web architecture. Uses the same math as
artifacts/03_design.md: three layers, 2 deg roll, per-column arc shear, analytic
continuous exposure (per-layer directional box integration), then tint/bloom/
CA/grain and a rolling-shutter row remap.

Key look decisions (matched to refs/frames/full_120.png):
  * high-frequency detail: leaves are SMALL compared to the ~42px smear, so the
    exposure turns them into fine horizontal streaks instead of bokeh blobs;
  * bright mid-tones: mean V ~105, dark coverage ~15%, p90 gray ~210;
  * green hue ~110 deg (teal-leaning), not yellow-green;
  * thin dark branches/twigs in every layer break the white sky into ribbons.

Usage:
    python src/canopy_frame.py --out artifacts/preview/frame_preview.png
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import cv2
import numpy as np


def srgb_to_linear(x: np.ndarray) -> np.ndarray:
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def contrast_curve(x: np.ndarray, strength: float = 0.40) -> np.ndarray:
    """Mild S-curve in display space: deepen shadows, lift highlights.

    smoothstep keeps 0.5 fixed, pulls the toe toward 0 and the shoulder toward
    1, which is what gives the reference its deep green shadows next to
    blown-out sky without lifting the whole frame.
    """
    y = np.clip(x, 0.0, 1.0)
    s = y * y * (3.0 - 2.0 * y)
    return y * (1.0 - strength) + s * strength


def hsv_color(h_deg: float, s: float, v: float) -> tuple[int, int, int]:
    hsv = np.uint8([[[int(h_deg / 2.0) % 180, int(np.clip(s, 0, 1) * 255), int(np.clip(v, 0, 1) * 255)]]])
    bgr = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)[0, 0]
    return int(bgr[0]), int(bgr[1]), int(bgr[2])


def make_sky(w: int, h: int, rng: np.random.Generator) -> np.ndarray:
    """Pale, slightly green-white sky. Not blue; the reference is warm-white."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    u, v = xx / w, yy / h
    base = np.array([0.87, 0.95, 0.92], np.float32)  # RGB, greenish white
    img = base[None, None, :] * (0.93 + 0.12 * (1 - v[..., None]))
    glow = np.exp(-(((u - 0.58) ** 2) / 0.10 + ((v - 0.12) ** 2) / 0.06))
    img = img + glow[..., None] * np.array([0.10, 0.08, 0.04], np.float32)
    return np.clip(img, 0, 1)


def make_understory(w: int, h: int, rng: np.random.Generator) -> np.ndarray:
    """Dark leaf mass behind the sprites, so gaps read as shadow, not sky.

    Deliberately not black: reference dark coverage (V<40) is only ~15%.
    """
    small = rng.normal(0, 1, (max(2, h // 10), max(2, w // 10))).astype(np.float32)
    coarse = cv2.resize(small, (w, h), interpolation=cv2.INTER_CUBIC)
    coarse = cv2.GaussianBlur(coarse, (0, 0), 9)
    coarse = (coarse - coarse.min()) / max(1e-6, coarse.max() - coarse.min())
    fine = cv2.GaussianBlur(rng.normal(0, 1, (h, w)).astype(np.float32), (0, 0), 1.2)
    tex = np.clip(0.55 * coarse + 0.45 * (fine * 0.5 + 0.5), 0, 1)
    v = 0.05 + 0.26 * tex
    hue = 104 + 12 * coarse
    hsv = np.dstack([np.clip(hue / 2.0, 0, 179), np.full_like(v, 0.62 * 255), v * 255]).astype(np.uint8)
    bgr = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR).astype(np.float32) / 255.0
    return srgb_to_linear(bgr[..., ::-1])


def make_gaps(w: int, h: int, rng: np.random.Generator) -> list[tuple[float, float, float]]:
    """Multi-scale openings: a few large sky regions plus medium/small gaps."""
    gaps: list[tuple[float, float, float]] = []
    for cx, cy, rr in [(0.20, 0.64, 96), (0.48, 0.86, 86), (0.06, 0.18, 82),
                       (0.80, 0.26, 74), (0.44, 0.10, 64), (0.70, 0.60, 56),
                       (0.92, 0.78, 58)]:
        for _ in range(7):
            gaps.append((
                w * cx + rng.normal(0, rr * 0.48),
                h * cy + rng.normal(0, rr * 0.38),
                rr * rng.uniform(0.18, 0.44),
            ))
    for _ in range(24):
        gaps.append((rng.uniform(0, w), rng.uniform(0, h), rng.uniform(10, 30)))
    for _ in range(42):
        gaps.append((rng.uniform(0, w), rng.uniform(0, h), rng.uniform(4, 10)))
    return gaps


def gap_mask(w: int, h: int, gaps: list[tuple[float, float, float]],
             rng: np.random.Generator, softness: float = 1.1) -> np.ndarray:
    """Irregular holes: overlapping ellipses with ragged noise edges."""
    mask = np.zeros((h, w), np.float32)
    for gx, gy, gr in gaps:
        for _ in range(int(rng.integers(2, 5))):
            ox, oy = rng.normal(0, gr * 0.45, 2)
            ax = max(2, int(gr * rng.uniform(0.45, 0.95)))
            ay = max(2, int(gr * rng.uniform(0.30, 0.80)))
            ang = float(rng.uniform(0, 180))
            cv2.ellipse(mask, (int(gx + ox), int(gy + oy)), (ax, ay), ang, 0, 360, 1.0, -1, cv2.LINE_AA)
    noise = cv2.GaussianBlur(rng.normal(0, 1, (h, w)).astype(np.float32), (0, 0), 5.0)
    noise = np.clip(0.55 + 0.55 * noise, 0, 1)
    mask = np.clip(mask * noise * 1.25, 0, 1)
    return np.clip(cv2.GaussianBlur(mask, (0, 0), softness), 0, 1)


def draw_leaf_layer(w: int, h: int, rng: np.random.Generator, count: int,
                    ax_range: tuple[float, float], ay_ratio: tuple[float, float],
                    hue_range: tuple[float, float], sat: float,
                    v_range: tuple[float, float],
                    gaps: list[tuple[float, float, float]],
                    trunk: bool = False, skip_gaps: bool = True,
                    twigs: int = 0, horiz_branches: int = 0,
                    scale: float = 1.0) -> np.ndarray:
    """Return an RGBA float32 layer in linear RGB (premultiplied later)."""
    bgr = np.zeros((h, w, 3), np.uint8)
    alpha = np.zeros((h, w), np.uint8)

    # clustered canopy: leaves grow in clumps, not uniformly
    n_clusters = max(10, count // 120)
    clusters = [(rng.uniform(-40, w + 40), rng.uniform(-40, h + 40)) for _ in range(n_clusters)]
    for _ in range(count):
        if rng.random() < 0.80:
            cx, cy = clusters[int(rng.integers(0, n_clusters))]
            x = cx + rng.normal(0, 46 * scale)
            y = cy + rng.normal(0, 34 * scale)
        else:
            x, y = rng.uniform(-30, w + 30), rng.uniform(-30, h + 30)
        if skip_gaps and any((x - gx) ** 2 + (y - gy) ** 2 < (gr * 1.02) ** 2 for gx, gy, gr in gaps):
            continue
        ax = int(max(1, rng.uniform(*ax_range) * scale))
        ay = max(1, int(ax * rng.uniform(*ay_ratio)))
        ang = float(rng.uniform(0, 180))
        hue = rng.uniform(*hue_range)
        val = rng.uniform(*v_range)
        if rng.random() < 0.24:  # backlit leaves: lighter, a touch more yellow
            hue = max(70.0, hue - rng.uniform(6, 16))
            val = min(1.0, val + rng.uniform(0.18, 0.38))
        if rng.random() < 0.05:  # a few sunlit highlights
            hue = max(70.0, hue - rng.uniform(10, 22))
            val = min(1.0, 0.68 + rng.uniform(0.0, 0.28))
        col = hsv_color(hue, sat, val)
        cv2.ellipse(bgr, (int(x), int(y)), (ax, ay), ang, 0, 360, col, -1, cv2.LINE_AA)
        if rng.random() < 0.5:
            edge = hsv_color(hue, min(1.0, sat + 0.06), val * 0.58)
            cv2.ellipse(bgr, (int(x), int(y)), (ax, ay), ang, 0, 360, edge, 1, cv2.LINE_AA)
        cv2.ellipse(alpha, (int(x), int(y)), (ax, ay), ang, 0, 360, 255, -1, cv2.LINE_AA)

    if trunk:
        for x0, wdt, shade in [(int(w * 0.14), 30, 0.20), (int(w * 0.63), 20, 0.22), (int(w * 0.86), 36, 0.16)]:
            pts = np.array([[x0 + int(14 * math.sin(y / 90)), y] for y in range(-20, h + 20, 18)], np.int32)
            col = hsv_color(32, 0.42, shade)
            cv2.polylines(bgr, [pts], False, col, wdt, cv2.LINE_AA)
            cv2.polylines(alpha, [pts], False, 255, wdt, cv2.LINE_AA)
            for _ in range(5):
                ox = int(rng.normal(0, wdt * 0.28))
                bark = hsv_color(32, 0.30, shade + rng.uniform(0.05, 0.13))
                cv2.polylines(bgr, [pts + np.array([ox, 0], np.int32)], False, bark,
                              max(1, int(wdt * rng.uniform(0.06, 0.14))), cv2.LINE_AA)

    # branches / twigs: thin, soft, olive-toned lines; after the exposure smear
    # they become faint grey streaks that texture the sky rather than hard bars.
    for _ in range(twigs):
        x0, y0 = rng.uniform(-60, w + 60), rng.uniform(-30, h + 30)
        ang = rng.uniform(0, math.pi)
        ln = rng.uniform(80, 260) * scale
        x1, y1 = x0 + ln * math.cos(ang), y0 + ln * math.sin(ang)
        col = hsv_color(rng.uniform(38, 56), 0.38, rng.uniform(0.10, 0.20))
        t = max(1, int(rng.uniform(1, 2) * scale))
        cv2.line(bgr, (int(x0), int(y0)), (int(x1), int(y1)), col, t, cv2.LINE_AA)
        cv2.line(alpha, (int(x0), int(y0)), (int(x1), int(y1)), 255, t, cv2.LINE_AA)

    # near-horizontal branches: almost parallel to the camera motion, so the
    # exposure smear barely touches them. Kept short, thin, lighter and broken so
    # they read as embedded twigs, not hard power lines.
    for _ in range(horiz_branches):
        y0 = rng.uniform(-0.05 * h, 1.05 * h)
        x_start = rng.uniform(-0.2 * w, 0.55 * w)
        total = rng.uniform(0.16 * w, 0.40 * w)
        slope = rng.uniform(-0.09, 0.09)
        t = max(1, int(rng.uniform(1.0, 2.2) * scale))
        shade = rng.uniform(0.12, 0.24)
        col = hsv_color(rng.uniform(40, 60), 0.34, shade)
        cursor = 0.0
        for _seg in range(int(rng.integers(1, 4))):
            seg_len = total * rng.uniform(0.20, 0.46)
            n = 10
            pts = []
            for i in range(n + 1):
                tt = i / n
                px = x_start + cursor + seg_len * tt
                wob = math.sin(tt * math.pi * rng.uniform(1.0, 2.0)) * rng.uniform(0, 2)
                py = y0 + slope * (px - x_start) + wob
                pts.append([int(px), int(py)])
            pts = np.array(pts, np.int32)
            cv2.polylines(bgr, [pts], False, col, t, cv2.LINE_AA)
            cv2.polylines(alpha, [pts], False, 255, t, cv2.LINE_AA)
            cursor += seg_len + total * rng.uniform(0.05, 0.20)

    rgb = srgb_to_linear(bgr[..., ::-1].astype(np.float32) / 255.0)
    a = alpha.astype(np.float32) / 255.0
    return np.dstack([rgb, a])


def erase_gaps(layer_rgba: np.ndarray, mask: np.ndarray, amount: float = 0.92) -> np.ndarray:
    out = layer_rgba.copy()
    out[..., 3] *= (1.0 - amount * mask)
    return out


def defocus(layer: np.ndarray, px: float) -> np.ndarray:
    if px <= 0.2:
        return layer
    sigma = max(0.4, px / 2.4)
    out = layer.copy()
    out[..., :3] = cv2.GaussianBlur(out[..., :3], (0, 0), sigma)
    out[..., 3] = cv2.GaussianBlur(out[..., 3], (0, 0), sigma)
    return out


def rotate_layer(layer: np.ndarray, deg: float) -> np.ndarray:
    h, w = layer.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), deg, 1.0)
    return cv2.warpAffine(layer, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


def exposure_blur(layer: np.ndarray, length_px: float, roll_deg: float, arc_deg: float,
                  step_px: float = 1.0) -> np.ndarray:
    """Integrate the layer along a per-column motion direction (box PSF)."""
    h, w = layer.shape[:2]
    taps = max(6, int(math.ceil(length_px / step_px)) | 1)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    u = xx / (w - 1)
    theta = np.deg2rad(roll_deg + arc_deg * (0.5 - u))
    acc = np.zeros_like(layer, np.float32)
    for i in range(taps):
        t = (i / (taps - 1) - 0.5) * length_px
        map_x = xx + t * np.cos(theta)
        map_y = yy + t * np.sin(theta)
        acc += cv2.remap(layer, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return acc / taps


def composite(far: np.ndarray, mid: np.ndarray, near: np.ndarray, base: np.ndarray) -> np.ndarray:
    out = base
    for layer in (far, mid, near):
        a = layer[..., 3:4]
        out = layer[..., :3] * a + out * (1.0 - a)
    return out


def bloom(img: np.ndarray, amount: float, threshold: float = 0.9) -> np.ndarray:
    lum = img @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    width = max(0.2, 1.0 - min(threshold, 0.8))
    bright = np.clip((lum - threshold) / width, 0, 1)[..., None] * img
    h, w = lum.shape
    small = cv2.resize(bright, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
    b1 = cv2.GaussianBlur(small, (0, 0), 3.5)
    s2 = cv2.resize(b1, (w // 4, h // 4), interpolation=cv2.INTER_AREA)
    b2 = cv2.GaussianBlur(s2, (0, 0), 5.0)
    up = cv2.resize(b1, (w, h), interpolation=cv2.INTER_LINEAR)
    up2 = cv2.resize(b2, (w, h), interpolation=cv2.INTER_LINEAR)
    return img + amount * (0.60 * up + 0.40 * up2)


def chromatic_aberration(img: np.ndarray, px: float) -> np.ndarray:
    h, w = img.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = w / 2, h / 2
    dx, dy = xx - cx, yy - cy
    r = np.hypot(dx, dy)
    k = px / max(1e-3, r.max())
    out = img.copy()
    for ch, sign in ((0, 1.0), (2, -1.0)):
        mx = cx + dx * (1.0 + sign * k)
        my = cy + dy * (1.0 + sign * k)
        out[..., ch] = cv2.remap(img[..., ch], mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return out


def rolling_shutter(img: np.ndarray, k_omega: float, rs: float, tu: float) -> np.ndarray:
    h, w = img.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    q = yy / h - 0.5
    map_x = xx + k_omega * rs * tu * q
    return cv2.remap(img, map_x, yy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


def render_frame(spec: dict, seed: int, canvas_w: int | None = None, x_start: int = 0,
                 exposure: float = 1.75, frame_seed: int = 0) -> np.ndarray:
    """Render one output frame, optionally cropping a window out of a wider scene.

    `canvas_w` wider than `x_start + out_w` lets a sequence slide the crop window
    across a single baked scene, which is exactly a camera pan.
    """
    out_w = int(spec["render"]["width"])
    out_h = int(spec["render"]["height"])
    W = int(canvas_w or out_w)
    H = out_h
    rng = np.random.default_rng(seed)

    cam, expo, post = spec["camera"], spec["exposure"], spec["post"]
    roll = float(cam["roll_deg"])
    arc = float(cam.get("arc_shear_deg", 0))
    parallax = float(cam["parallax"])
    gains = (1.0 + parallax, 1.0, 1.0 - parallax)
    # screen-space angular speed: fixed to the OUTPUT width, not the wide canvas
    k_omega = float(cam["yaw_rate_deg_s"]) * out_w / float(spec["scene"]["fov_deg"])
    tu = 1.0 / float(spec["render"]["unique_fps"])
    shutter = float(expo["shutter_s"])
    sat = float(spec["scene"]["palette"]["saturation"])
    sx = W / out_w  # keep leaf density constant on a wider canvas

    gaps = make_gaps(W, H, rng)
    gmask = gap_mask(W, H, gaps, rng)

    # sky only shows through the holes; everywhere else is dark leaf mass.
    # HDR sky: after the ~42px smear its core still clips to white.
    sky = srgb_to_linear(make_sky(W, H, rng))
    sky = sky * (1.0 + 0.05 * rng.normal(0, 1, sky.shape).astype(np.float32))
    sky = np.clip(sky, 0, None) * 2.8
    under = make_understory(W, H, rng)
    base = under * (1 - gmask[..., None]) + sky * gmask[..., None]
    base = exposure_blur(np.dstack([base, np.ones((H, W), np.float32)]),
                         k_omega * shutter * gains[2], roll, arc, step_px=1.0)[..., :3]

    # far layer: half resolution, tiny dense leaves, heavy defocus.
    # drawn at half res, so leaf radii here are doubled after the upscale.
    hw, hh = max(2, W // 2), max(2, H // 2)
    far = draw_leaf_layer(hw, hh, rng, int(9000 * sx), (1.0, 2.8), (0.35, 0.75),
                          (102, 124), sat, (0.14, 0.42), gaps, trunk=False,
                          skip_gaps=False, twigs=30, horiz_branches=2)
    far = rotate_layer(far, roll)
    far = cv2.resize(far, (W, H), interpolation=cv2.INTER_LINEAR)
    far = erase_gaps(far, gmask)
    far[..., 3] = np.clip(far[..., 3], 0, 1)
    far = defocus(far, 5.0)
    far[..., :3] *= far[..., 3:4]
    far = exposure_blur(far, k_omega * shutter * gains[0], roll, arc, step_px=2.0)

    # mid layer: the bulk of the texture, many small leaves + twigs
    mid = draw_leaf_layer(W, H, rng, int(11000 * sx), (2.5, 6.5), (0.32, 0.70),
                          (102, 126), sat, (0.20, 0.62), gaps, trunk=False,
                          skip_gaps=True, twigs=int(90 * sx), horiz_branches=5)
    mid = erase_gaps(mid, gmask)
    mid = rotate_layer(mid, roll)
    mid = defocus(mid, 1.0)
    mid[..., :3] *= mid[..., 3:4]
    mid = exposure_blur(mid, k_omega * shutter * gains[1], roll, arc, step_px=1.0)

    # near layer: in front of the sky, so NOT erased by gaps; its leaves, trunks
    # and twigs are what break the white openings into ribbons
    near = draw_leaf_layer(W, H, rng, int(1800 * sx), (6, 16), (0.24, 0.50),
                           (104, 126), sat, (0.20, 0.66), gaps, trunk=True,
                           skip_gaps=False, twigs=int(70 * sx), horiz_branches=6,
                           scale=1.4)
    near = rotate_layer(near, roll)
    near[..., :3] *= near[..., 3:4]
    near = exposure_blur(near, k_omega * shutter * gains[2], roll, arc, step_px=1.0)

    img = composite(far, mid, near, base)
    img = img * exposure

    # crop the output window BEFORE screen-space post (vignette/CA/RS)
    img = np.ascontiguousarray(img[:, x_start:x_start + out_w])

    # highlight rolloff/tint toward the spec's cool highlight colour
    lum = img @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    mask = np.clip((lum - 1.1) / 1.2, 0, 1)[..., None]
    tint = np.array(post["highlight_tint"], np.float32)
    img = img * (1 - 0.18 * mask) + tint[None, None, :] * mask * 0.55

    yy, xx = np.mgrid[0:out_h, 0:out_w].astype(np.float32)
    r2 = ((xx - out_w / 2) / (out_w / 2)) ** 2 + ((yy - out_h / 2) / (out_h / 2)) ** 2
    img = img * (1.0 - float(post["vignette"]) * np.clip(r2, 0, 1))[..., None]

    img = bloom(img, float(post["bloom"]) * 0.55, threshold=0.98)
    img = chromatic_aberration(img, float(post["ca_px"]))
    img = rolling_shutter(img, k_omega, float(expo["rolling_shutter"]), tu)

    img = linear_to_srgb(np.clip(img, 0, 1))
    img = contrast_curve(img, 0.40)
    grng = np.random.default_rng(seed + 777 + frame_seed)
    img = img + grng.normal(0, float(post["grain"]) * 0.14, img.shape).astype(np.float32)
    img = np.clip(img, 0, 1)
    return (img[..., ::-1] * 255).astype(np.uint8)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="artifacts/preview/frame_preview.png")
    ap.add_argument("--seed", type=int, default=20261203)
    ap.add_argument("--exposure", type=float, default=1.75, help="linear exposure lift before gamma")
    args = ap.parse_args()

    root = Path(__file__).resolve().parents[1]
    spec = json.loads((root / "artifacts" / "02_spec.json").read_text(encoding="utf-8"))

    bgr = render_frame(spec, args.seed, exposure=args.exposure)
    out = root / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", bgr)
    if not ok:
        raise RuntimeError("encode failed")
    buf.tofile(str(out))
    cam, expo = spec["camera"], spec["exposure"]
    w = int(spec["render"]["width"])
    k_omega = float(cam["yaw_rate_deg_s"]) * w / float(spec["scene"]["fov_deg"])
    shutter = float(expo["shutter_s"])
    parallax = float(cam["parallax"])
    gains = (1.0 + parallax, 1.0, 1.0 - parallax)
    print(json.dumps({"out": str(out), "size": [w, int(spec["render"]["height"])],
                      "roll_deg": float(cam["roll_deg"]),
                      "arc_deg": float(cam.get("arc_shear_deg", 0)), "gains": gains,
                      "blur_px": [round(k_omega * shutter * gg, 2) for gg in gains]}, indent=2))


if __name__ == "__main__":
    main()
