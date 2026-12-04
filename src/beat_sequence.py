"""One image per beat at 130 BPM, each with randomized parameters.

130 BPM @ 4/4 -> one beat = 60/130 s; one minute = 130 beats.
Renders 130 stills (fragment mode by default, canopy optional) and concatenates
them into a 60 s video.

Usage:
    python src/beat_sequence.py --image 256efb...jpg --engine fragment
    python src/beat_sequence.py --limit 3 --no-video
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np

from canopy_fragments import fragment_frame
from canopy_frame import srgb_to_linear
from canopy_rot import PANEL, build_strip, post_process, sample_frame

ROOT = Path(__file__).resolve().parents[1]
BASE_SPEC = json.loads((ROOT / "artifacts" / "02_spec.json").read_text(encoding="utf-8"))


def make_beat(engine: str, i: int, image: str, base_seed: int,
              out_dir: Path) -> dict:
    rng = np.random.default_rng(base_seed + i * 9973)
    spec = copy.deepcopy(BASE_SPEC)
    spec["render"]["width"] = 1280
    spec["render"]["height"] = 720
    spec["camera"]["yaw_rate_deg_s"] = float(rng.uniform(8, 30))
    spec["camera"]["roll_deg"] = float(rng.uniform(-3, 3))
    spec["exposure"]["shutter_s"] = float(rng.uniform(0.07, 0.16))
    spec["exposure"]["rolling_shutter"] = 0.25
    seed = base_seed + i

    if engine == "canopy":
        style = dict(PANEL["soft"])
        style.update({
            "hue": float(rng.uniform(90, 132)),
            "hue_spread": float(rng.uniform(6, 18)),
            "sat": float(rng.uniform(0.5, 0.75)),
            "density": float(rng.uniform(0.7, 1.6)),
            "defocus_mul": float(rng.uniform(0.5, 2.0)),
            "gap_scale": float(rng.uniform(1.2, 1.9)),
            "exposure": float(rng.uniform(1.2, 1.8)),
            "contrast": float(rng.uniform(0.35, 0.55)),
            "bloom": float(rng.uniform(0.4, 0.8)),
            "vignette": float(rng.uniform(0.2, 0.4)),
            "grain": float(rng.uniform(0.03, 0.06)),
        })
        fov = float(spec["scene"]["fov_deg"])
        strip = build_strip(spec, style, seed, fov + 12.0)
        strip["az0"] = -math.radians(fov) / 2 - math.radians(6.0)
        img = sample_frame(strip, spec, 0.0) * style["exposure"]
        bgr = post_process(spec, style, img, seed)
        meta = {"engine": "canopy", "yaw": spec["camera"]["yaw_rate_deg_s"],
                "shutter": spec["exposure"]["shutter_s"], "roll": spec["camera"]["roll_deg"]}
    else:
        style = dict(PANEL["soft"])
        style.update({
            "exposure": float(rng.uniform(0.95, 1.25)),
            "contrast": float(rng.uniform(0.30, 0.55)),
            "bloom": float(rng.uniform(0.25, 0.60)),
            "vignette": float(rng.uniform(0.15, 0.40)),
            "grain": float(rng.uniform(0.02, 0.06)),
        })
        params = {
            "density": float(rng.uniform(0.7, 1.6)),
            "size_scale": float(rng.uniform(0.7, 1.5)),
            "feather": float(rng.uniform(0.14, 0.30)),
            "defocus_scale": float(rng.uniform(0.4, 1.6)),
            "reshuffle": 0,
        }
        bgr = fragment_frame(image, spec, style, seed, params)
        meta = {"engine": "fragment", **params, "yaw": spec["camera"]["yaw_rate_deg_s"],
                "shutter": spec["exposure"]["shutter_s"], "roll": spec["camera"]["roll_deg"],
                "exposure": style["exposure"]}

    path = out_dir / f"beat_{i:03d}.png"
    ok, buf = cv2.imencode(".png", bgr)
    if not ok:
        raise RuntimeError("encode failed")
    buf.tofile(str(path))
    meta.update({"beat": i, "seed": seed, "file": path.name})
    return meta


def encode(beats_dir: Path, paths: list[Path], bpm: float, fps: int, out: Path) -> None:
    beat = 60.0 / bpm
    total = len(paths) * beat
    list_path = beats_dir / f"concat_{fps}.txt"
    lines = ["ffconcat version 1.0"]
    for p in paths:
        lines.append(f"file '{p.name}'")
        lines.append(f"duration {beat:.12f}")
    lines.append(f"file '{paths[-1].name}'")
    list_path.write_text("\n".join(lines), encoding="utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(list_path),
        "-vf", f"fps={fps},format=yuv420p",
        "-t", f"{total:.6f}",
        "-c:v", "libx264", "-crf", "16", "-movflags", "+faststart",
        str(out),
    ], check=True)
    print("wrote", out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default="256efb85030b4f4018adacf745cd98a7.jpg")
    ap.add_argument("--engine", default="fragment", choices=["fragment", "canopy"])
    ap.add_argument("--bpm", type=float, default=130.0)
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--limit", type=int, default=0, help="0 = full length")
    ap.add_argument("--seed", type=int, default=20261204)
    ap.add_argument("--out-dir", default="out/beats")
    ap.add_argument("--video-prefix", default="out/beat")
    ap.add_argument("--no-video", action="store_true")
    args = ap.parse_args()

    beats = int(round(args.bpm * args.seconds / 60.0))
    if args.limit:
        beats = args.limit
    beats_dir = ROOT / args.out_dir
    if beats_dir.exists():
        for f in beats_dir.glob("beat_*.png"):
            f.unlink()
    beats_dir.mkdir(parents=True, exist_ok=True)

    paths = []
    manifest = []
    for i in range(beats):
        meta = make_beat(args.engine, i, args.image, args.seed, beats_dir)
        paths.append(beats_dir / meta["file"])
        manifest.append(meta)
        print(f"beat {i + 1}/{beats}  seed={meta['seed']}")

    (beats_dir / "beats.json").write_text(
        json.dumps({"bpm": args.bpm, "seconds": args.seconds, "beats": beats,
                    "engine": args.engine, "seed": args.seed, "items": manifest},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    if not args.no_video:
        prefix = ROOT / args.video_prefix
        encode(beats_dir, paths, args.bpm, 25, Path(str(prefix) + "_25fps.mp4"))
        encode(beats_dir, paths, args.bpm, 26, Path(str(prefix) + "_26fps.mp4"))


if __name__ == "__main__":
    main()
