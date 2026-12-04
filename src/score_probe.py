"""Score the blind vision probe against the hidden ground truth.

Usage:
    python src/score_probe.py --results artifacts/probe/results --gt <path>
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

IMAGES = ["a", "b", "c", "ref"]


def extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("no JSON object found")
    return json.loads(text[start:end + 1])


def load_results(results_dir: Path) -> dict[str, dict]:
    out = {}
    for path in sorted(results_dir.glob("*.json")):
        try:
            data = extract_json(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            out[path.stem] = {"_error": str(exc)}
            continue
        out[path.stem] = data
    return out


def angle_error(pred, gt) -> float:
    if pred is None:
        return 180.0
    try:
        p = float(pred) % 180.0
    except (TypeError, ValueError):
        return 180.0
    d = abs(p - float(gt)) % 180.0
    return min(d, 180.0 - d)


def normalize_color(value) -> str:
    s = str(value or "").lower()
    if "cyan" in s or "teal" in s or "blue" in s:
        return "cyan"
    if "warm" in s or "orange" in s or "yellow" in s:
        return "warm"
    if "neutral" in s or "white" in s or "none" in s:
        return "neutral"
    if "green" in s:
        return "green"
    return s


def score_one(img: str, pred: dict, gt: dict) -> dict:
    err = angle_error(pred.get("streak_axis_deg"), gt["angle"])
    ptype = str(pred.get("trail_type", "")).lower().strip()
    type_ok = ptype == gt["type"]
    copies_ok = True
    if gt["type"] == "discrete_echo":
        try:
            copies_ok = pred.get("echo_copies") is not None and abs(int(pred["echo_copies"]) - int(gt["copies"])) <= 1
        except (TypeError, ValueError):
            copies_ok = False
    # A/B are green foliage with neutral white balance; either description is
    # acceptable. C is the only frame with an added cyan cast, so it must be cyan.
    ncolor = normalize_color(pred.get("color_cast"))
    if img in ("a", "b"):
        color_ok = ncolor in ("green", "neutral")
    elif img == "c":
        color_ok = ncolor == "cyan"
    else:
        color_ok = True
    return {
        "angle_pred": pred.get("streak_axis_deg"),
        "angle_gt": gt["angle"],
        "angle_error": round(err, 1),
        "angle_ok": err <= 10,
        "type_pred": ptype,
        "type_gt": gt["type"],
        "type_ok": type_ok,
        "copies_pred": pred.get("echo_copies"),
        "copies_gt": gt["copies"],
        "copies_ok": copies_ok,
        "color_pred": pred.get("color_cast"),
        "color_gt": gt.get("color"),
        "color_ok": color_ok,
        "confidence": pred.get("confidence"),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="artifacts/probe/results")
    ap.add_argument("--gt", required=True)
    ap.add_argument("--out", default="artifacts/probe/score.json")
    ap.add_argument("--report", default="artifacts/probe/report.md")
    args = ap.parse_args()

    gt = json.loads(Path(args.gt).read_text(encoding="utf-8"))
    results = load_results(Path(args.results))

    scored = {}
    for model, data in results.items():
        if "_error" in data:
            scored[model] = {"error": data["_error"], "total": 0}
            continue
        per = {}
        for img in IMAGES:
            pred = data.get(img)
            if not isinstance(pred, dict):
                per[img] = {"error": "missing key"}
                continue
            per[img] = score_one(img, pred, gt[img])
        valid = [v for v in per.values() if "error" not in v]
        angle_ok = sum(1 for v in valid if v["angle_ok"])
        type_ok = sum(1 for v in valid if v["type_ok"])
        copies_ok = sum(
            1 for img, v in per.items()
            if "error" not in v and gt[img]["type"] == "discrete_echo" and v["copies_ok"]
        )
        color_ok = sum(
            1 for img, v in per.items()
            if img in ("a", "b", "c") and "error" not in v and v["color_ok"]
        )
        total = angle_ok + type_ok + copies_ok + color_ok
        mean_err = sum(v["angle_error"] for v in valid) / max(1, len(valid))
        scored[model] = {
            "per_image": per,
            "angle_ok": f"{angle_ok}/4",
            "type_ok": f"{type_ok}/4",
            "copies_ok": f"{copies_ok}/1",
            "color_ok": f"{color_ok}/3",
            "total": total,
            "max_total": 12,
            "mean_angle_error_deg": round(mean_err, 1),
            "pass": angle_ok >= 3 and type_ok >= 3 and copies_ok >= 1 and color_ok >= 2,
        }

    ranked = dict(sorted(scored.items(), key=lambda kv: (kv[1].get("total", 0), -kv[1].get("mean_angle_error_deg", 999)), reverse=True))
    payload = {"ground_truth": gt, "models": ranked}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = ["# 视觉盲测结果", "", "| 模型 | 方向 | 形态 | 副本 | 色彩 | 总分 | 平均角度误差 | 通过 |", "|---|---|---|---|---|---|---|---|"]
    for model, s in ranked.items():
        if "error" in s:
            lines.append(f"| {model} | - | - | - | - | 0 | - | 读取失败 |")
            continue
        lines.append(
            f"| {model} | {s['angle_ok']} | {s['type_ok']} | {s['copies_ok']} | {s['color_ok']} | "
            f"{s['total']}/12 | {s['mean_angle_error_deg']} deg | {'PASS' if s['pass'] else 'FAIL'} |"
        )
    report = Path(args.report)
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
