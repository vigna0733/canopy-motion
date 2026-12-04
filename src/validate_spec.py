"""Sanity-check a 02_spec.json before any rendering starts.

Usage:
    python src/validate_spec.py artifacts/02_spec.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> None:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "artifacts/02_spec.json")
    spec = json.loads(path.read_text(encoding="utf-8"))
    errors: list[str] = []
    warnings: list[str] = []

    for key in ("render", "scene", "camera", "exposure", "post", "acceptance"):
        if key not in spec:
            errors.append(f"missing section: {key}")
    if errors:
        print("\n".join(errors))
        raise SystemExit(1)

    r, s, c, e = spec["render"], spec["scene"], spec["camera"], spec["exposure"]

    for key in ("width", "height", "fps", "unique_fps", "hold_frames"):
        if key not in r:
            errors.append(f"render.{key} missing")
    for key in ("pitch_deg", "fov_deg", "layers"):
        if key not in s:
            errors.append(f"scene.{key} missing")
    for key in ("yaw_rate_deg_s",):
        if key not in c:
            errors.append(f"camera.{key} missing")
    for key in ("shutter_s", "echo_count", "continuous_blur_px", "rolling_shutter"):
        if key not in e:
            errors.append(f"exposure.{key} missing")

    if errors:
        print("\n".join(errors))
        raise SystemExit(1)

    fps, ufps, hold = float(r["fps"]), float(r["unique_fps"]), int(r["hold_frames"])
    if abs(ufps * hold - fps) > 0.05:
        errors.append(f"unique_fps*hold_frames={ufps * hold:.2f} != fps={fps:.2f}")

    shutter = float(e["shutter_s"])
    angle = shutter * ufps * 360.0
    if "shutter_angle_deg" in e and abs(float(e["shutter_angle_deg"]) - angle) > 5:
        warnings.append(f"shutter_angle_deg={e['shutter_angle_deg']} but shutter_s*ufps*360={angle:.1f}")

    yaw = float(c["yaw_rate_deg_s"])
    blur = yaw * shutter / float(s["fov_deg"]) * float(r["width"])
    target = float(e["continuous_blur_px"])
    if target > 0 and abs(blur - target) / target > 0.20:
        warnings.append(f"continuous_blur_px={target} but yaw*shutter/fov*width={blur:.1f}")

    if int(e["echo_count"]) < 1:
        errors.append("echo_count must be >= 1 (1 = off)")
    if float(e["rolling_shutter"]) > 0.5:
        warnings.append("rolling_shutter > 0.5 may look broken")

    metrics = {a.get("metric") for a in spec["acceptance"] if isinstance(a, dict)}
    for m in ("motion_direction", "trail_length", "trail_continuity"):
        if m not in metrics:
            warnings.append(f"acceptance metric missing: {m}")

    if errors:
        print("ERRORS:")
        print("\n".join(errors))
    if warnings:
        print("WARNINGS:")
        print("\n".join(warnings))
    if not errors and not warnings:
        print("spec OK")
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
