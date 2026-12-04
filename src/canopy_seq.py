"""Render a short motion preview from the S3 design.

A camera pan is a moving crop window over a single baked scene, so we render one
wide canvas and slide a 1280x720 window across it. Unique frames are produced at
8.333 fps and each is held for 3 container frames, matching the reference's
25 fps / 3-frame repeat cadence.

Usage:
    python src/canopy_seq.py --frames 12 --out artifacts/preview/canopy_seq.mp4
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

from canopy_frame import render_frame


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=12, help="number of unique frames")
    ap.add_argument("--seed", type=int, default=20261203)
    ap.add_argument("--exposure", type=float, default=1.75)
    ap.add_argument("--out", default="artifacts/preview/canopy_seq.mp4")
    ap.add_argument("--dir", default="artifacts/preview/seq")
    args = ap.parse_args()

    root = Path(__file__).resolve().parents[1]
    spec = json.loads((root / "artifacts" / "02_spec.json").read_text(encoding="utf-8"))

    out_w = int(spec["render"]["width"])
    out_h = int(spec["render"]["height"])
    unique_fps = float(spec["render"]["unique_fps"])
    hold = int(spec["render"]["hold_frames"])
    fps = int(spec["render"]["fps"])
    k_omega = float(spec["camera"]["yaw_rate_deg_s"]) * out_w / float(spec["scene"]["fov_deg"])
    step = k_omega / unique_fps  # screen px advanced per unique frame
    n = args.frames

    canvas_w = int(math.ceil(out_w + step * (n - 1))) + 4
    print(json.dumps({"unique_frames": n, "step_px": round(step, 2),
                      "canvas_w": canvas_w, "out": [out_w, out_h]}, indent=2))

    seq_dir = root / args.dir
    if seq_dir.exists():
        shutil.rmtree(seq_dir)
    seq_dir.mkdir(parents=True, exist_ok=True)

    unique_paths = []
    for i in range(n):
        x0 = int(round(i * step))
        bgr = render_frame(spec, args.seed, canvas_w=canvas_w, x_start=x0,
                           exposure=args.exposure, frame_seed=i)
        p = seq_dir / f"unique_{i:03d}.png"
        ok, buf = cv2.imencode(".png", bgr)
        if not ok:
            raise RuntimeError("encode failed")
        buf.tofile(str(p))
        unique_paths.append(p)
        print(f"frame {i + 1}/{n} -> {p.name}")

    # expand to a 25 fps image sequence: each unique frame held for `hold` frames
    hold_dir = seq_dir / "hold"
    if hold_dir.exists():
        shutil.rmtree(hold_dir)
    hold_dir.mkdir(parents=True, exist_ok=True)
    k = 0
    for p in unique_paths:
        for _ in range(hold):
            shutil.copyfile(p, hold_dir / f"f_{k:04d}.png")
            k += 1
    # last unique frame holds the remaining frames to hit a clean container length
    total_target = int(round(n * fps / unique_fps))
    while k < total_target:
        shutil.copyfile(unique_paths[-1], hold_dir / f"f_{k:04d}.png")
        k += 1

    out_path = root / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-framerate", str(fps), "-i", str(hold_dir / "f_%04d.png"),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
        "-movflags", "+faststart", str(out_path),
    ]
    subprocess.run(cmd, check=True)
    print(json.dumps({"out": str(out_path), "container_frames": k,
                      "seconds": round(k / fps, 3)}, indent=2))


if __name__ == "__main__":
    main()
