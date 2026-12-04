"""S0b: does the streak direction vary across the frame (arc) or not (planar yaw)?

Structure tensor only reports the single dominant blur axis. A pitched-up yaw
projects a *curved* optical-flow field, so the honest question is how much the
local motion direction actually rotates across the image. Farneback flow on a
moving frame pair answers that with numbers instead of adjectives.

Usage:
    python src/s0_streak_field.py --input refs/reference_canopy.mp4
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np


def read_moving_pair(path: Path, step: int = 3) -> tuple[np.ndarray, np.ndarray, int]:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise SystemExit(f"cannot open video: {path}")
    frames: list[np.ndarray] = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    if len(frames) < step + 2:
        raise SystemExit("video too short")

    # pick the pair with the largest global displacement, i.e. the moving shot
    best_i, best_dx = 0, -1.0
    for i in range(0, len(frames) - step, max(1, len(frames) // 12)):
        a = cv2.cvtColor(frames[i], cv2.COLOR_BGR2GRAY).astype(np.float32)
        b = cv2.cvtColor(frames[i + step], cv2.COLOR_BGR2GRAY).astype(np.float32)
        win = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_32F)
        (dx, _dy), resp = cv2.phaseCorrelate(a, b, win)
        if resp > 0.1 and abs(dx) > best_dx:
            best_i, best_dx = i, abs(dx)
    return frames[best_i], frames[best_i + step], best_i


def flow_field(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    ga = cv2.GaussianBlur(ga, (5, 5), 0)
    gb = cv2.GaussianBlur(gb, (5, 5), 0)
    return cv2.calcOpticalFlowFarneback(
        ga, gb, None,
        pyr_scale=0.5, levels=4, winsize=25, iterations=4,
        poly_n=7, poly_sigma=1.5, flags=0,
    )


def fold180(deg: np.ndarray | float) -> np.ndarray | float:
    """Fold a direction into (-90, 90] so that left/right branches agree."""
    return (np.asarray(deg) + 90.0) % 180.0 - 90.0


def cell_stats(flow: np.ndarray, rows: int = 3, cols: int = 4) -> list[dict]:
    h, w = flow.shape[:2]
    out = []
    for r in range(rows):
        for c in range(cols):
            y0, y1 = int(h * r / rows), int(h * (r + 1) / rows)
            x0, x1 = int(w * c / cols), int(w * (c + 1) / cols)
            fx = flow[y0:y1, x0:x1, 0].ravel()
            fy = flow[y0:y1, x0:x1, 1].ravel()
            mx, my = float(np.median(fx)), float(np.median(fy))
            mag = float(np.hypot(mx, my))
            # use only pixels that are actually moving, else the angle is noise
            moving = np.hypot(fx, fy) >= 1.0
            fx = fx[moving]
            fy = fy[moving]
            ang = fold180(np.degrees(np.arctan2(fy, fx))) if fx.size else np.array([0.0])
            dens = float(np.mean(moving)) if fx.size else 0.0
            out.append({
                "row": r,
                "col": c,
                "cx": (x0 + x1) // 2,
                "cy": (y0 + y1) // 2,
                "vx_median": round(mx, 2),
                "vy_median": round(my, 2),
                "mag_px": round(mag, 2),
                "angle_deg": round(float(fold180(np.degrees(np.arctan2(my, mx)))), 1),
                "angle_iqr_deg": round(float(np.percentile(ang, 75) - np.percentile(ang, 25)), 1),
                "moving_fraction": round(dens, 3),
                # a cell is only trustworthy when it has real displacement and
                # a coherent direction; otherwise the median angle is garbage
                "coherent": bool(mag >= 30.0 and float(np.percentile(ang, 75) - np.percentile(ang, 25)) <= 10.0),
            })
    return out


def fit_trend(cells: list[dict]) -> dict:
    use = [c for c in cells if c.get("coherent")]
    if len(use) < 3:
        return {"slope_deg_per_100px": None, "r2": None, "n_cells": len(use)}
    xs = np.array([c["cx"] for c in use], np.float32)
    ys = np.array([c["angle_deg"] for c in use], np.float32)
    A = np.stack([xs, np.ones(len(use))], axis=1)
    coef, *_ = np.linalg.lstsq(A, ys, rcond=None)
    pred = A @ coef
    ss_res = float(((ys - pred) ** 2).sum())
    ss_tot = float(((ys - ys.mean()) ** 2).sum())
    return {
        "slope_deg_per_100px": round(float(coef[0]) * 100.0, 2),
        "r2": round(1.0 - ss_res / max(1e-9, ss_tot), 3),
        "angle_range_deg": round(float(ys.max() - ys.min()), 1),
        "angle_std_deg": round(float(ys.std()), 2),
        "n_cells": len(use),
        "n_rejected": len(cells) - len(use),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="refs/reference_canopy.mp4")
    ap.add_argument("--step", type=int, default=3)
    ap.add_argument("--out", default="artifacts/00b_motion_field.json")
    args = ap.parse_args()

    root = Path(__file__).resolve().parents[1]
    a, b, idx = read_moving_pair(root / args.input, args.step)
    flow = flow_field(a, b)
    cells = cell_stats(flow)

    # column-averaged angle, to separate "arc" from "constant planar shift"
    by_col: dict[int, list[float]] = {}
    for c in cells:
        if c.get("coherent"):
            by_col.setdefault(c["col"], []).append(c["angle_deg"])
    col_angle = {col: round(float(np.median(v)), 1) for col, v in sorted(by_col.items())}

    trend = fit_trend(cells)
    regime = "planar_yaw"
    if trend.get("angle_range_deg") is not None:
        rng = trend["angle_range_deg"]
        if rng >= 25.0:
            regime = "curved_arc_field"
        elif rng >= 10.0:
            regime = "weak_arc"
    payload = {
        "source": str(args.input),
        "pair": {"first_frame": idx, "step_frames": args.step},
        "grid": {"rows": 3, "cols": 4},
        "cells": cells,
        "column_median_angle_deg": col_angle,
        "trend": trend,
        "regime": regime,
        "interpretation": {
            "planar_yaw": "flow direction roughly constant across x: model as 2D horizontal shift",
            "weak_arc": "mild direction change: plane shift is acceptable, optional slight per-column shear",
            "curved_arc_field": "flow rotates across x: use spherical/cylindrical camera or per-column warp",
        }[regime],
    }
    out = root / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "pair_frame": idx,
        "regime": regime,
        "column_angle_deg": col_angle,
        "trend": trend,
        "out": str(out),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
