"""Local server for the B architecture: parameter panel + Python rendering.

Serves the static panel from `web/`, and exposes `POST /render` which runs the
*quality engine* (`canopy_rot.py`) and returns a URL to the produced PNG/MP4.
Final pixels always come from Python, so quality matches the approved previews.

Usage:
    python src/serve.py --port 8130
    # open http://localhost:8130/
"""

from __future__ import annotations

import argparse
import json
import math
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import cv2
import numpy as np

from canopy_fragments import fragment_clip, fragment_frame
from canopy_rot import PANEL, build_strip, post_process, render_sequence, sample_frame

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
OUT = ROOT / "artifacts" / "render"
OUT.mkdir(parents=True, exist_ok=True)

BASE_SPEC = json.loads((ROOT / "artifacts" / "02_spec.json").read_text(encoding="utf-8"))
DEFAULT_IMAGE = "256efb85030b4f4018adacf745cd98a7.jpg"


def _fragment_params(p: dict) -> dict:
    return {
        "density": float(p.get("frag_density", 1.0)),
        "size_scale": float(p.get("frag_size", 1.0)),
        "feather": float(p.get("frag_feather", 0.22)),
        "defocus_scale": float(p.get("frag_defocus", 1.0)),
        "reshuffle": int(p.get("frag_reshuffle", 0)),
    }


def _fragment_style(style: dict, p: dict) -> dict:
    s = dict(style)
    # the source is usually a photo; damp the exposure so it does not blow out
    s["exposure"] = float(p.get("exposure", 1.65)) * 0.62
    return s


def _image_path(p: dict) -> str:
    return p.get("image") or DEFAULT_IMAGE


def params_to_spec_style(p: dict) -> tuple[dict, dict]:
    import copy
    spec = copy.deepcopy(BASE_SPEC)
    style = {
        "hue": float(p.get("hue", 110)),
        "hue_spread": float(p.get("hue_spread", 12)),
        "sat": float(p.get("sat", 0.62)),
        "density": float(p.get("density", 1.0)),
        "defocus_mul": float(p.get("defocus", 1.5)),
        "exposure": float(p.get("exposure", 1.65)),
        "contrast": float(p.get("contrast", 0.56)),
        "bloom": float(p.get("bloom", 0.72)),
        "grain": float(p.get("grain", 0.05)),
        "vignette": float(p.get("vignette", 0.30)),
        "gap_scale": float(p.get("gap_scale", 1.55)),
    }
    spec["camera"]["yaw_rate_deg_s"] = float(p.get("yaw_rate", 19.52))
    spec["exposure"]["shutter_s"] = float(p.get("shutter", 0.11))
    spec["camera"]["roll_deg"] = float(p.get("roll", 2.0))
    spec["camera"]["pitch_deg"] = float(p.get("pitch", 21.0))
    spec["exposure"]["rolling_shutter"] = float(p.get("rs", 0.25))
    return spec, style


def render_frame_file(p: dict) -> Path:
    spec, style = params_to_spec_style(p)
    w = int(p.get("width", 960))
    h = int(round(w * 9 / 16))
    spec["render"]["width"] = w
    spec["render"]["height"] = h
    seed = int(p.get("seed", 20261203))

    if p.get("engine") == "fragment":
        style = _fragment_style(style, p)
        bgr = fragment_frame(_image_path(p), spec, style, seed, _fragment_params(p))
    else:
        fov = float(spec["scene"]["fov_deg"])
        strip = build_strip(spec, style, seed, fov + 12.0)
        strip["az0"] = -math.radians(fov) / 2 - math.radians(6.0)
        img = sample_frame(strip, spec, 0.0) * style["exposure"]
        bgr = post_process(spec, style, img, seed)

    out = OUT / f"frame_{int(time.time() * 1000)}.png"
    ok, buf = cv2.imencode(".png", bgr)
    if not ok:
        raise RuntimeError("encode failed")
    buf.tofile(str(out))
    return out


def render_video_file(p: dict) -> Path:
    import shutil
    import subprocess
    spec, style = params_to_spec_style(p)
    seconds = float(p.get("seconds", 8.0))
    seed = int(p.get("seed", 20261203))
    ts = int(time.time() * 1000)
    seq_dir = OUT / f"seq_{ts}"
    fps = int(spec["render"]["fps"])
    hold = int(spec["render"]["hold_frames"])

    if p.get("engine") == "fragment":
        style = _fragment_style(style, p)
        paths = fragment_clip(_image_path(p), spec, style, seed, seconds,
                             _fragment_params(p), seq_dir)
        hold_dir = seq_dir / "hold"
        if hold_dir.exists():
            shutil.rmtree(hold_dir)
        hold_dir.mkdir(parents=True, exist_ok=True)
        k = 0
        for path in paths:
            for _ in range(hold):
                shutil.copyfile(path, hold_dir / f"f_{k:04d}.png")
                k += 1
        src = hold_dir / "f_%04d.png"
    else:
        render_sequence(spec, style, seed, seconds, seq_dir, style["exposure"])
        src = seq_dir / "hold" / "f_%04d.png"

    out = OUT / f"video_{ts}.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-framerate", str(fps), "-i", str(src),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
        "-movflags", "+faststart", str(out),
    ], check=True)
    shutil.rmtree(seq_dir, ignore_errors=True)
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        try:
            if path.startswith("/render_out/"):
                f = OUT / path[len("/render_out/"):]
                if not f.exists():
                    return self._send(404, b"not found", "text/plain")
                ctype = "video/mp4" if f.suffix == ".mp4" else "image/png"
                return self._send(200, f.read_bytes(), ctype)
            if path in ("/", ""):
                path = "/index.html"
            f = (WEB / path.lstrip("/")).resolve()
            if not str(f).startswith(str(WEB.resolve())) or not f.exists():
                return self._send(404, b"not found", "text/plain")
            import mimetypes
            ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
            return self._send(200, f.read_bytes(), ctype)
        except Exception as e:  # noqa: BLE001
            return self._send(500, str(e).encode(), "text/plain")

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/render":
            return self._send(404, b"not found", "text/plain")
        try:
            n = int(self.headers.get("Content-Length", "0"))
            p = json.loads(self.rfile.read(n) or b"{}")
            kind = p.get("kind", p.get("mode", "frame"))
            if kind == "video":
                out = render_video_file(p)
            else:
                out = render_frame_file(p)
            url = "/render_out/" + out.name
            return self._send(200, json.dumps({"url": url, "name": out.name}).encode(),
                              "application/json")
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            return self._send(500, json.dumps({"error": str(e)}).encode(), "application/json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8130)
    args = ap.parse_args()
    srv = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    print(f"serving http://localhost:{args.port}/  (render out -> {OUT})")
    srv.serve_forever()


if __name__ == "__main__":
    main()
