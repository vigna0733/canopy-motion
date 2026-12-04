"""Measure a generated clip/frame set with the same yardsticks as S0.

S0 measured the reference with phase correlation, structure tensor, row bands and
HSV. QA must use the same instruments, otherwise "looks close" replaces numbers.
This script accepts a video, a directory of unique frames, or a single PNG.

Usage:
    python src/measure_output.py --input out/iter01/preview.mp4 --spec artifacts/02_spec.json
    python src/measure_output.py --input out/iter01/frames --spec artifacts/02_spec.json
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import cv2
import numpy as np

from s0_analyze import color_stats, gray, phase_shift, streak_axis


def imread_unicode(path: Path) -> np.ndarray | None:
    data = np.fromfile(str(path), dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


def load_frames(path: Path) -> tuple[list[np.ndarray], float | None]:
    if path.is_dir():
        files = sorted(p for p in path.iterdir() if p.suffix.lower() in {".png", ".jpg", ".jpeg"})
        frames = [f for f in (imread_unicode(p) for p in files) if f is not None]
        return frames, None
    if path.suffix.lower() in {".png", ".jpg", ".jpeg"}:
        img = imread_unicode(path)
        return ([img] if img is not None else []), None

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise SystemExit(f"cannot open {path}")
    fps = float(cap.get(cv2.CAP_PROP_FPS)) or None
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    return frames, fps


def duplicate_stats(frames: list[np.ndarray]) -> dict:
    diffs = [float(np.mean(cv2.absdiff(frames[i], frames[i + 1]))) for i in range(len(frames) - 1)]
    change = [i for i, d in enumerate(diffs) if d > 1.0]
    gaps = np.diff(change) if len(change) > 1 else np.array([1])
    return {
        "n_frames": len(frames),
        "unique_every_n_frames": int(round(float(np.median(gaps)))) if len(gaps) else 1,
        "duplicate_diff_median": float(np.median([d for d in diffs if d <= 1.0])) if any(d <= 1.0 for d in diffs) else 0.0,
    }


def pick_pair(frames: list[np.ndarray], step: int) -> tuple[int, int]:
    """Pick the pair with the strongest coherent horizontal motion."""
    best = (0, min(step, len(frames) - 1))
    best_score = -1.0
    for i in range(0, max(1, len(frames) - step), max(1, len(frames) // 8)):
        a, b = gray(frames[i]).astype(np.float32), gray(frames[i + step]).astype(np.float32)
        win = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_32F)
        (dx, _dy), resp = cv2.phaseCorrelate(a, b, win)
        score = abs(dx) * resp
        if score > best_score:
            best, best_score = (i, i + step), score
    return best


def row_bands(frames: list[np.ndarray], i0: int, i1: int) -> dict:
    a, b = gray(frames[i0]), gray(frames[i1])
    h = a.shape[0]
    bands = {"top": slice(0, h // 3), "mid": slice(h // 3, 2 * h // 3), "bottom": slice(2 * h // 3, h)}
    out = {}
    for name, sl in bands.items():
        dx, dy, r = phase_shift(a[sl].astype(np.float32), b[sl].astype(np.float32))
        out[name] = {"dx": round(dx, 2), "dy": round(dy, 2), "response": round(r, 3)}
    out["delta_dx_bottom_minus_top"] = round(out["bottom"]["dx"] - out["top"]["dx"], 2)
    return out


def column_angles(frames: list[np.ndarray], i0: int, i1: int, cols: int = 4, rows: int = 3) -> dict:
    ga = cv2.GaussianBlur(gray(frames[i0]), (5, 5), 0)
    gb = cv2.GaussianBlur(gray(frames[i1]), (5, 5), 0)
    flow = cv2.calcOpticalFlowFarneback(
        ga, gb, None, pyr_scale=0.5, levels=4, winsize=25,
        iterations=4, poly_n=7, poly_sigma=1.5, flags=0,
    )
    h, w = flow.shape[:2]
    cells = []
    for r in range(rows):
        for c in range(cols):
            y0, y1 = int(h * r / rows), int(h * (r + 1) / rows)
            x0, x1 = int(w * c / cols), int(w * (c + 1) / cols)
            fx = flow[y0:y1, x0:x1, 0].ravel()
            fy = flow[y0:y1, x0:x1, 1].ravel()
            mx, my = float(np.median(fx)), float(np.median(fy))
            mag = float(np.hypot(mx, my))
            ang = np.degrees(np.arctan2(fy, fx))
            ang = (ang + 90.0) % 180.0 - 90.0
            iqr = float(np.percentile(ang, 75) - np.percentile(ang, 25))
            cells.append({
                "col": c, "row": r, "cx": (x0 + x1) // 2,
                "mag_px": round(mag, 1),
                "angle_deg": round(float((math.degrees(math.atan2(my, mx)) + 90.0) % 180.0 - 90.0), 1),
                "coherent": bool(mag >= 30.0 and iqr <= 10.0),
            })
    good = [c["angle_deg"] for c in cells if c["coherent"]]
    mags = [c["mag_px"] for c in cells if c["coherent"]]
    mag_ratio = round(max(mags) / min(mags), 2) if len(mags) >= 2 and min(mags) > 0 else None
    return {
        "cells": cells,
        "coherent_angle_range_deg": round(max(good) - min(good), 1) if len(good) >= 2 else None,
        "coherent_mag_min_px": round(min(mags), 1) if mags else None,
        "coherent_mag_max_px": round(max(mags), 1) if mags else None,
        # a pure yaw has no depth parallax, so this ratio should stay near 1.0;
        # a large value means layers are being given very different speeds
        "coherent_mag_ratio": mag_ratio,
        "n_coherent": len(good),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--spec", default="artifacts/02_spec.json")
    ap.add_argument("--out", default=None)
    ap.add_argument("--step", type=int, default=None, help="unique frames between pair; default hold_frames")
    args = ap.parse_args()

    root = Path(__file__).resolve().parents[1]
    frames, container_fps = load_frames(root / args.input if not Path(args.input).is_absolute() else Path(args.input))
    if len(frames) < 2:
        raise SystemExit("need at least 2 frames")

    spec = json.loads((root / args.spec).read_text(encoding="utf-8")) if (root / args.spec).exists() else {}
    hold = int(spec.get("render", {}).get("hold_frames", 1))
    step = args.step or hold
    step = max(1, min(step, len(frames) - 1))

    dup = duplicate_stats(frames)
    i0, i1 = pick_pair(frames, step)
    dx, dy, resp = phase_shift(gray(frames[i0]).astype(np.float32), gray(frames[i1]).astype(np.float32))

    axis, axis_meta = streak_axis(frames[i1])
    color = color_stats(frames[i1])
    bands = row_bands(frames, i0, i1)
    shear = column_angles(frames, i0, i1)

    ufps = spec.get("render", {}).get("unique_fps")
    shutter = spec.get("exposure", {}).get("shutter_s")
    width = frames[0].shape[1]
    shutter_frac = None
    blur_proxy = abs(dx)
    if ufps and shutter:
        shutter_frac = min(1.0, float(shutter) * float(ufps))
        blur_proxy = abs(dx) * shutter_frac

    payload = {
        "input": str(args.input),
        "size": [width, frames[0].shape[0]],
        "container_fps": container_fps,
        "frame_repetition": dup,
        "pair": {"i0": i0, "i1": i1, "step": step, "dx": round(dx, 2), "dy": round(dy, 2), "response": round(resp, 3)},
        "streak": {"axis_deg_mod180": round(axis, 1), **{k: round(float(v), 2) for k, v in axis_meta.items()}},
        "blur_proxy_px": round(blur_proxy, 1),
        "blur_proxy_fraction_width": round(blur_proxy / width, 4),
        "shutter_fraction": round(shutter_frac, 3) if shutter_frac is not None else None,
        "row_bands": bands,
        "flow_shear": shear,
        "color": color,
    }

    warnings = []
    if abs(dx) / width > 0.10:
        warnings.append(
            f"pair displacement {abs(dx) / width:.3f} of width is too large for consecutive "
            "unique frames; the input is probably a sparse frame set, so blur_proxy is invalid"
        )
    if dup["unique_every_n_frames"] > 1 and abs(dup["unique_every_n_frames"] - hold) > 0:
        warnings.append(
            f"detected repetition every {dup['unique_every_n_frames']} frames but spec says hold_frames={hold}"
        )
    payload["warnings"] = warnings
    payload["blur_proxy_valid"] = not any("blur_proxy is invalid" in w for w in warnings)
    if not payload["blur_proxy_valid"]:
        payload["blur_proxy_fraction_width"] = None

    # pass/fail against the acceptance list that exists in the spec
    checks = []
    acc = {a.get("metric"): a for a in spec.get("acceptance", []) if isinstance(a, dict)}
    if "motion_direction" in acc:
        a = acc["motion_direction"]
        err = abs((axis - float(a.get("target_deg", 0))) % 180.0)
        err = min(err, 180.0 - err)
        checks.append({"metric": "motion_direction", "value": round(err, 1),
                       "tolerance": a.get("tolerance_deg"), "pass": err <= float(a.get("tolerance_deg", 10))})
    if "trail_length" in acc:
        a = acc["trail_length"]
        target = float(a["target"])
        if payload["blur_proxy_fraction_width"] is None:
            checks.append({"metric": "trail_length", "value": None, "target": target,
                           "pass": False, "reason": "invalid pair spacing; cannot measure blur"})
        else:
            rel = abs(payload["blur_proxy_fraction_width"] - target) / target
            checks.append({"metric": "trail_length", "value": payload["blur_proxy_fraction_width"],
                           "target": target, "relative_error": round(rel, 3),
                           "pass": rel <= float(a.get("tolerance_rel", 0.25))})
    if "flow_shear" in acc:
        a = acc["flow_shear"]
        value = shear["coherent_angle_range_deg"]
        ok = value is not None and abs(value - float(a.get("target_deg", 16))) <= float(a.get("tolerance_deg", 8))
        checks.append({"metric": "flow_shear", "value": value,
                       "target": a.get("target_deg"), "tolerance": a.get("tolerance_deg"), "pass": ok})
    if "artifacts" in acc:
        a = acc["artifacts"]
        rng = a.get("pass", {}).get("rolling_shutter_dx_bottom_minus_top_px")
        value = bands["delta_dx_bottom_minus_top"]
        ok = rng is None or (float(rng[0]) <= value <= float(rng[1]))
        checks.append({"metric": "rolling_shutter_delta_dx", "value": value, "target": rng, "pass": ok})
    payload["checks"] = checks
    payload["all_pass"] = all(c["pass"] for c in checks) if checks else None

    out = Path(args.out) if args.out else root / "artifacts" / "qa" / f"measure_{Path(args.input).stem}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "streak_axis_deg": payload["streak"]["axis_deg_mod180"],
        "blur_proxy_fraction_width": payload["blur_proxy_fraction_width"],
        "flow_shear_range_deg": shear["coherent_angle_range_deg"],
        "flow_mag_ratio": shear["coherent_mag_ratio"],
        "rolling_delta_dx": bands["delta_dx_bottom_minus_top"],
        "unique_every": dup["unique_every_n_frames"],
        "all_pass": payload["all_pass"],
        "out": str(out),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
