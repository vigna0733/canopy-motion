"""Probe: sweep camera pitch and report the two reference metrics.

Builds one strip, then samples two consecutive unique frames per pitch and runs
the same instruments measure_output.py uses:
  * flow_shear      -> coherent optical-flow angle range (reference ~11.5 deg)
  * delta_dx        -> bottom-minus-top band displacement (reference [-12,-2.5])

Usage:
    python src/probe_pitch.py
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from canopy_rot import PANEL, build_strip, post_process, sample_frame
from measure_output import column_angles, row_bands

ROOT = Path(__file__).resolve().parents[1]


def main():
    import json
    spec = json.loads((ROOT / "artifacts" / "02_spec.json").read_text(encoding="utf-8"))
    style = dict(PANEL["soft"])
    spec["render"]["width"] = 1280
    spec["render"]["height"] = 720
    spec["render"]["unique_fps"] = 8.3333333

    fov = float(spec["scene"]["fov_deg"])
    yaw = abs(float(spec["camera"]["yaw_rate_deg_s"]))
    seconds = 1.0
    travel = yaw * seconds
    swath = travel + fov + 20.0
    strip = build_strip(spec, style, 20261203, swath)
    strip["az0"] = -math.radians(fov) / 2 - math.radians(10.0)

    step = math.radians(yaw) / float(spec["render"]["unique_fps"])
    expo = style["exposure"]

    print("pitch | flow_shear | delta_dx | mag_ratio | n_coherent")
    for pitch in [0, 6, 9, 12, 15, 18, 21, 24, 28]:
        spec["camera"]["pitch_deg"] = float(pitch)
        f0 = post_process(spec, style, sample_frame(strip, spec, 0.0) * expo, 0)
        f1 = post_process(spec, style, sample_frame(strip, spec, step) * expo, 1)
        sh = column_angles([f0, f1], 0, 1)
        rb = row_bands([f0, f1], 0, 1)
        print(f"{pitch:5.1f} | {str(sh['coherent_angle_range_deg']):>10} | "
              f"{rb['delta_dx_bottom_minus_top']:>8} | {str(sh['coherent_mag_ratio']):>9} | {sh['n_coherent']}")


if __name__ == "__main__":
    main()
