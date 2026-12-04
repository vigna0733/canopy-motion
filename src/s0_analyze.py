"""S0: objective measurements for the reference clip.

No model calls. Produces artifacts/00_measurements.json, a contact sheet and
768px frames that the vision models can read later.

Usage:
    python src/s0_analyze.py --input refs/reference_canopy.mp4
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import cv2
import numpy as np


def read_video(path: Path) -> tuple[list[np.ndarray], float]:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise SystemExit(f"cannot open video: {path}")
    fps = float(cap.get(cv2.CAP_PROP_FPS)) or 25.0
    frames: list[np.ndarray] = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    if not frames:
        raise SystemExit(f"no frames decoded: {path}")
    return frames, fps


def gray(frame: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)


def imwrite_unicode(path: Path, image: np.ndarray) -> None:
    ok, buf = cv2.imencode(".png", image)
    if not ok:
        raise RuntimeError(f"encode failed: {path}")
    buf.tofile(str(path))


def duplicate_stats(frames: list[np.ndarray]) -> dict:
    diffs = [
        float(np.mean(cv2.absdiff(frames[i], frames[i + 1])))
        for i in range(len(frames) - 1)
    ]
    threshold = 1.0
    change = [i for i, d in enumerate(diffs) if d > threshold]
    gaps = np.diff(change) if len(change) > 1 else np.array([1])
    unique_every = int(round(float(np.median(gaps)))) if len(gaps) else 1
    unique_every = max(1, unique_every)
    return {
        "n_frames": len(frames),
        "unique_every_n_frames": unique_every,
        "effective_fps": None,  # filled by caller
        "mean_abs_diff_between_unique": float(np.median([d for d in diffs if d > threshold]))
        if any(d > threshold for d in diffs)
        else 0.0,
        "duplicate_diff_median": float(np.median([d for d in diffs if d <= threshold]))
        if any(d <= threshold for d in diffs)
        else 0.0,
    }


def phase_shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float, float]:
    win = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_32F)
    (dx, dy), response = cv2.phaseCorrelate(a.astype(np.float32), b.astype(np.float32), win)
    return float(dx), float(dy), float(response)


def global_motion(frames: list[np.ndarray], step: int, fps: float) -> tuple[dict, list[tuple[float, float]]]:
    g = [gray(f).astype(np.float32) for f in frames]
    sample = max(step, int(round(fps)))
    shifts: list[tuple[float, float]] = []
    responses: list[float] = []
    for i in range(0, max(1, len(g) - step), sample):
        dx, dy, r = phase_shift(g[i], g[i + step])
        shifts.append((dx, dy))
        responses.append(r)
    if not shifts:
        shifts = [(0.0, 0.0)]
        responses = [0.0]
    dxs = np.array([s[0] for s in shifts])
    dys = np.array([s[1] for s in shifts])
    moving = np.abs(dxs) >= 2.0
    # Static tail/credits would drag the median toward zero; measure the moving shot.
    use = dxs[moving] if moving.any() else dxs
    use_dy = dys[moving] if moving.any() else dys
    use_resp = np.array(responses)[moving] if moving.any() else np.array(responses)
    return {
        "method": f"phase correlation, frame i vs i+{step}",
        "step_frames": step,
        "interval_s": step / fps,
        "samples": len(shifts),
        "moving_samples": int(moving.sum()),
        "static_fraction": float(1.0 - moving.mean()),
        "dx_px_median": float(np.median(use)),
        "dx_px_range": [float(use.min()), float(use.max())],
        "dy_px_median": float(np.median(use_dy)),
        "response_median": float(np.median(use_resp)),
    }, shifts


def row_band_shifts(frames: list[np.ndarray], step: int) -> dict:
    g = gray(frames[len(frames) // 2]).astype(np.float32)
    h = g.shape[0]
    bands = {"top": slice(0, h // 3), "mid": slice(h // 3, 2 * h // 3), "bottom": slice(2 * h // 3, h)}
    out = {}
    for name, sl in bands.items():
        dx, dy, r = phase_shift(g[sl], gray(frames[min(len(frames) - 1, len(frames) // 2 + step)])[sl].astype(np.float32))
        out[name] = {"dx": dx, "dy": dy, "response": r}
    out["delta_dx_top_to_bottom"] = out["top"]["dx"] - out["bottom"]["dx"]
    return out


def streak_axis(frame: np.ndarray) -> tuple[float, dict]:
    g = gray(frame).astype(np.float32)
    h, w = g.shape
    c = g[int(h * 0.1): int(h * 0.9), int(w * 0.1): int(w * 0.9)]
    c = c - cv2.GaussianBlur(c, (0, 0), 3)
    gx = cv2.Sobel(c, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(c, cv2.CV_32F, 0, 1, ksize=3)
    energies = {}
    for deg in range(0, 180):
        th = math.radians(deg)
        d = gx * math.cos(th) + gy * math.sin(th)
        energies[deg] = float(np.mean(d * d))
    axis = min(energies, key=energies.get)
    return float(axis), {
        "axis_deg_mod180": float(axis),
        "min_energy": energies[axis],
        "max_energy": float(max(energies.values())),
        "contrast": float(max(energies.values()) / max(1e-6, energies[axis])),
    }


def color_stats(frame: np.ndarray) -> dict:
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h = hsv[:, :, 0].astype(np.float32) * 2.0
    s = hsv[:, :, 1].astype(np.float32) / 255.0
    v = hsv[:, :, 2].astype(np.float32) / 255.0
    green = (h > 70) & (h < 170) & (s > 0.3) & (v > 0.12)
    return {
        "green_pixel_fraction": float(green.mean()),
        "green_hue_median_deg": float(np.median(h[green])) if green.any() else None,
        "green_hue_range_deg": [float(np.percentile(h[green], 10)), float(np.percentile(h[green], 90))]
        if green.any()
        else None,
        "mean_saturation_green": float(s[green].mean()) if green.any() else None,
        "clipped_highlights_fraction_v_gt_097": float((v > 0.97).mean()),
        "mean_bgr": [float(x) for x in frame.reshape(-1, 3).mean(axis=0)],
    }


def make_contact_sheet(frames: list[np.ndarray], out_path: Path, thumb_w: int = 320) -> None:
    picks = np.linspace(0, len(frames) - 1, min(12, len(frames))).astype(int)
    thumbs = []
    for idx in picks:
        f = frames[int(idx)]
        h, w = f.shape[:2]
        th = int(round(thumb_w * h / w))
        t = cv2.resize(f, (thumb_w, th), interpolation=cv2.INTER_AREA)
        cv2.putText(t, f"#{int(idx)}", (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(t, f"#{int(idx)}", (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
        thumbs.append(t)
    cols = 4
    rows = math.ceil(len(thumbs) / cols)
    th, tw = thumbs[0].shape[:2]
    sheet = np.zeros((rows * th, cols * tw, 3), np.uint8)
    for i, t in enumerate(thumbs):
        r, c = divmod(i, cols)
        sheet[r * th:(r + 1) * th, c * tw:(c + 1) * tw] = t
    imwrite_unicode(out_path, sheet)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="refs/reference_canopy.mp4")
    ap.add_argument("--out", default="artifacts/00_measurements.json")
    ap.add_argument("--frames-dir", default="refs/frames_s0")
    ap.add_argument("--contact", default="refs/contact_sheet_s0.png")
    ap.add_argument("--assumed-hfov", type=float, default=65.0)
    args = ap.parse_args()

    video = Path(args.input)
    frames, fps = read_video(video)
    rep = duplicate_stats(frames)
    rep["effective_fps"] = fps / rep["unique_every_n_frames"]
    step = rep["unique_every_n_frames"]

    motion, shifts = global_motion(frames, step, fps)
    w = frames[0].shape[1]
    motion["fraction_width_per_interval"] = abs(motion["dx_px_median"]) / w
    motion["fraction_width_per_s"] = motion["fraction_width_per_interval"] / motion["interval_s"]
    motion["yaw_rate_deg_s_estimate"] = motion["fraction_width_per_s"] * args.assumed_hfov
    motion["assumed_hfov_deg"] = args.assumed_hfov

    mid = len(frames) // 2
    axis, axis_meta = streak_axis(frames[mid])
    rolls = row_band_shifts(frames, step)

    out = {
        "source": {
            "file": str(video).replace("\\", "/"),
            "size": [int(frames[0].shape[1]), int(frames[0].shape[0])],
            "fps": fps,
            "n_frames": len(frames),
            "duration_s": len(frames) / fps,
        },
        "frame_repetition": rep,
        "global_motion": motion,
        "streak": {
            **axis_meta,
            "blur_length_proxy_px": abs(motion["dx_px_median"]),
            "note": "blur proxy assumes ~360-degree shutter over one unique-frame interval",
        },
        "rolling_shutter": rolls,
        "color": color_stats(frames[mid]),
        "notes": [
            "yaw rate is screen-space, derived with an assumed horizontal FOV; not a real-world rotation speed.",
            "duplicate frames are packaging/stop-motion, not motion blur.",
        ],
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    frames_dir = Path(args.frames_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)
    picks = np.linspace(0, len(frames) - 1, min(12, len(frames))).astype(int)
    for i, idx in enumerate(picks):
        f = frames[int(idx)]
        scale = 768 / max(f.shape[:2])
        if scale < 1:
            f = cv2.resize(f, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        imwrite_unicode(frames_dir / f"f_{i:02d}_src{int(idx):03d}.png", f)

    make_contact_sheet(frames, Path(args.contact))

    print(json.dumps({
        "source": out["source"],
        "unique_fps": rep["effective_fps"],
        "global_dx_px": motion["dx_px_median"],
        "yaw_rate_deg_s": motion["yaw_rate_deg_s_estimate"],
        "streak_axis_deg": axis,
        "rolling_delta_dx": rolls["delta_dx_top_to_bottom"],
        "green_hue": out["color"]["green_hue_median_deg"],
        "clip": out["color"]["clipped_highlights_fraction_v_gt_097"],
        "out": str(out_path),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
