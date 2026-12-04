"""Apply the project's optical pipeline to an arbitrary image.

Three geometric interpretations of "sample then stretch":
  A plane    : flat image, linear motion blur  -> rectangular streaks
  B cylinder : mirror-extended strip, rotational sampling (atan) -> arcs
  C layered  : sky / building / foliage split into 3 depth layers, each with
               its own defocus + exposure, composited front-to-back

Everything after the geometry (roll, vignette, bloom, CA, tonemap, grain) is the
same `post_process` used by the quality engine.

Usage:
    python src/canopy_image.py --image 256efb85030b4f4018adacf745cd98a7.jpg
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from canopy_frame import rolling_shutter, srgb_to_linear
from canopy_rot import PANEL, box_blur_u, post_process, sample_frame

ROOT = Path(__file__).resolve().parents[1]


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
    if anchor == "top":
        y0 = 0
    elif anchor == "bottom":
        y0 = nh - H
    else:
        y0 = (nh - H) // 2
    x0 = (nw - W) // 2
    return img[y0:y0 + H, x0:x0 + W]


def mirror_pad(img: np.ndarray, W: int) -> np.ndarray:
    h, w = img.shape[:2]
    pad = W - w
    if pad <= 0:
        return img[:, :W]
    left = pad // 2
    right = pad - left
    return cv2.copyMakeBorder(img, 0, 0, left, right, cv2.BORDER_REFLECT_101)


def masks_from_bgr(bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    S = hsv[..., 1].astype(np.float32) / 255.0
    V = hsv[..., 2].astype(np.float32) / 255.0
    b = bgr[..., 0].astype(np.float32)
    g = bgr[..., 1].astype(np.float32)
    r = bgr[..., 2].astype(np.float32)
    sky = ((b > r + 12) & (b > g + 4) & (V > 0.5)).astype(np.float32)
    sky = cv2.GaussianBlur(sky, (0, 0), 3.0)
    green = ((g > r + 8) & (g > b + 2) & (S > 0.18) & (V > 0.12) & (V < 0.85)).astype(np.float32)
    green = cv2.GaussianBlur(green, (0, 0), 2.0) * (1.0 - sky)
    return sky, green


def layer(img_lin: np.ndarray, alpha: np.ndarray, sigma: float,
          Wp: int, exposure_len: float) -> tuple[np.ndarray, np.ndarray]:
    pm = img_lin * alpha[..., None]
    a = alpha
    if sigma > 0.2:
        pm = cv2.GaussianBlur(pm, (0, 0), sigma)
        a = cv2.GaussianBlur(a, (0, 0), sigma)
    pm = mirror_pad(pm, Wp)
    a = mirror_pad(a, Wp)
    pm = box_blur_u(pm, exposure_len)
    a = box_blur_u(a, exposure_len)
    return pm, a


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--out-dir", default="artifacts/preview")
    ap.add_argument("--preset", default="soft", choices=list(PANEL))
    args = ap.parse_args()

    spec = json.loads((ROOT / "artifacts" / "02_spec.json").read_text(encoding="utf-8"))
    style = dict(PANEL[args.preset])
    # For a single still, a 21° pitch only reframes the crop (the arc shows up in
    # motion, not on one frame), so keep the original composition.
    spec["camera"]["pitch_deg"] = 0.0
    # keep the source exposure intact; the photo already has a bright sky
    style.update({"exposure": 1.0, "contrast": 0.42, "bloom": 0.35,
                  "vignette": 0.25, "grain": 0.03})

    out_w = int(spec["render"]["width"])
    out_h = int(spec["render"]["height"])
    fov = float(spec["scene"]["fov_deg"])
    cam, expo = spec["camera"], spec["exposure"]
    yaw_rad = float(cam["yaw_rate_deg_s"]) * np.pi / 180.0
    shutter = float(expo["shutter_s"])
    tu = 1.0 / float(spec["render"]["unique_fps"])

    bgr_src = imread_unicode(Path(args.image))
    bgr = cover_crop(bgr_src, out_w, out_h, anchor="top")
    lin = srgb_to_linear(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0)

    # strip geometry: swath slightly wider than the 65° view
    margin = 12.0
    swath_deg = fov + margin
    px_per_deg = out_w / fov
    Wp = int(round(swath_deg * px_per_deg))
    swath_rad = np.radians(swath_deg)
    demo_len = 0.75  # shorten the smear a little so the building stays readable
    exposure_len = yaw_rad * shutter * (Wp / swath_rad) * demo_len
    az0 = -np.radians(fov) / 2 - np.radians(margin) / 2

    f = (out_w / 2) / np.tan(np.radians(fov) / 2)
    k_omega = float(cam["yaw_rate_deg_s"]) * out_w / fov

    out_dir = ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    results = {}

    # ---------------- A: plane / linear blur -> rectangles
    plane = box_blur_u(lin.copy(), f * yaw_rad * shutter * demo_len)
    plane = rolling_shutter(plane, k_omega, float(expo["rolling_shutter"]), tu)
    a_img = post_process(spec, style, plane * style["exposure"], 101)
    results["A_plane"] = a_img

    # ---------------- B: cylinder / rotational sampling -> arcs
    # sample_frame's elevation mapping inverts v, so flip the strip first to keep
    # the photo upright.
    base_b, _ = layer(np.flipud(lin), np.ones((out_h, out_w), np.float32),
                      0.0, Wp, exposure_len)
    strip_b = {"Wp": Wp, "Hp": out_h, "base": base_b, "layers": [],
               "fov": fov, "swath_rad": swath_rad, "az0": az0}
    b_img = post_process(spec, style, sample_frame(strip_b, spec, 0.0) * style["exposure"], 202)
    results["B_cylinder"] = b_img

    # ---------------- C: layered sky / building / foliage
    sky, green = masks_from_bgr(bgr)
    building = np.clip(1.0 - sky - green, 0, 1)
    lin_f = np.flipud(lin)
    building_f = np.flipud(building).astype(np.float32)
    green_f = np.flipud(green).astype(np.float32)
    bg_rgb, _ = layer(lin_f, np.ones((out_h, out_w), np.float32), 6.0, Wp, exposure_len)
    mid_rgb, mid_a = layer(lin_f, building_f, 1.0, Wp, exposure_len)
    fg_rgb, fg_a = layer(lin_f, green_f, 0.0, Wp, exposure_len)
    strip_c = {"Wp": Wp, "Hp": out_h, "base": bg_rgb,
               "layers": [(mid_rgb, mid_a), (fg_rgb, fg_a)],
               "fov": fov, "swath_rad": swath_rad, "az0": az0}
    c_img = post_process(spec, style, sample_frame(strip_c, spec, 0.0) * style["exposure"], 303)
    results["C_layered"] = c_img

    for name, bgr_out in results.items():
        p = out_dir / f"img_{name}.png"
        ok, buf = cv2.imencode(".png", bgr_out)
        if not ok:
            raise RuntimeError("encode failed")
        buf.tofile(str(p))
        print("wrote", p)

    # comparison sheet (labels + source)
    tiles = []
    src_tile = cv2.resize(bgr, (640, 360))
    tiles.append(("source", src_tile))
    for name, im in results.items():
        tiles.append((name, cv2.resize(im, (640, 360))))
    sheet = np.zeros((2 * 380, 2 * 660, 3), np.uint8)
    for i, (name, im) in enumerate(tiles):
        r, c = divmod(i, 2)
        y0, x0 = r * 380 + 20, c * 660 + 10
        sheet[y0:y0 + 360, x0:x0 + 640] = im
        cv2.putText(sheet, name, (x0 + 6, y0 + 22), cv2.FONT_HERSHEY_SIMPLEX,
                    0.6, (0, 0, 255), 2)
    sheet_path = out_dir / "img_compare.png"
    ok, buf = cv2.imencode(".png", sheet)
    if not ok:
        raise RuntimeError("encode failed")
    buf.tofile(str(sheet_path))
    print("wrote", sheet_path)


if __name__ == "__main__":
    main()
