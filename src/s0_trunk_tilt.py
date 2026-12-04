"""S0c: measure trunk tilt, to separate a static camera roll from motion tilt.

A roll of 4 degrees would tilt every trunk 4 degrees off vertical. Measuring the
trunks directly is the cleanest way to decide whether `roll_deg` belongs in the
spec, or whether the 3-degree streak axis is just the motion being slightly
non-horizontal.

Usage:
    python src/s0_trunk_tilt.py
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np


def imread_unicode(path: Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    if img is None:
        raise SystemExit(f"cannot read {path}")
    return img


def line_angles(gray: np.ndarray) -> tuple[list[float], list[float]]:
    edges = cv2.Canny(gray, 40, 120)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)
    lines = cv2.HoughLinesP(
        edges, 1, np.pi / 360.0, threshold=55,
        minLineLength=45, maxLineGap=8,
    )
    if lines is None:
        return [], []
    near_vertical, weights = [], []
    for x1, y1, x2, y2 in lines[:, 0, :]:
        dx, dy = float(x2 - x1), float(y2 - y1)
        length = float(np.hypot(dx, dy))
        if length < 45:
            continue
        # angle from vertical, in degrees; sign kept (clockwise positive)
        tilt = float(np.degrees(np.arctan2(dx, abs(dy))))
        if abs(tilt) <= 25.0:
            near_vertical.append(tilt)
            weights.append(length)
    return near_vertical, weights


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    frames = sorted((root / "refs" / "frames_s0").glob("*.png"))
    targets = frames[::3] if frames else [root / "refs" / "frames" / "full_120.png"]

    tilts: list[float] = []
    wts: list[float] = []
    per_frame = []
    for path in targets:
        img = imread_unicode(path)
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        t, w = line_angles(gray)
        if not t:
            per_frame.append({"frame": path.name, "n_lines": 0})
            continue
        tilts.extend(t)
        wts.extend(w)
        per_frame.append({
            "frame": path.name,
            "n_lines": len(t),
            "median_tilt_deg": round(float(np.median(t)), 2),
        })

    if not tilts:
        raise SystemExit("no near-vertical lines found")

    tilts_arr = np.array(tilts, np.float32)
    wts_arr = np.array(wts, np.float32)
    order = np.argsort(tilts_arr)
    cw = np.cumsum(wts_arr[order])
    wmedian = float(tilts_arr[order][np.searchsorted(cw, cw[-1] / 2.0)])

    payload = {
        "n_lines": int(tilts_arr.size),
        "n_frames": len([p for p in per_frame if p.get("n_lines")]),
        "median_tilt_deg": round(float(np.median(tilts_arr)), 2),
        "weighted_median_tilt_deg": round(wmedian, 2),
        "mean_tilt_deg": round(float(np.mean(tilts_arr)), 2),
        "p10_p90_tilt_deg": [round(float(np.percentile(tilts_arr, 10)), 2),
                             round(float(np.percentile(tilts_arr, 90)), 2)],
        "per_frame": per_frame,
        "interpretation": (
            "statics: |weighted median| <= 1.5 deg means trunks are vertical, so the "
            "3 deg streak axis is motion tilt, and camera roll should stay near 0"
            if abs(wmedian) <= 1.5
            else "trunks are visibly tilted; roll is a real camera property, not just motion"
        ),
        "verdict": "roll_near_zero" if abs(wmedian) <= 1.5 else "roll_present",
    }
    out = root / "artifacts" / "00c_trunk_tilt.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "n_lines": payload["n_lines"],
        "weighted_median_tilt_deg": payload["weighted_median_tilt_deg"],
        "p10_p90": payload["p10_p90_tilt_deg"],
        "verdict": payload["verdict"],
        "out": str(out),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
