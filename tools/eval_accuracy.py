#!/usr/bin/env python3
"""Accuracy evaluation harness for board vision.

Usage:
  python tools/eval_accuracy.py eval/               # score all labeled photos
  python tools/eval_accuracy.py eval/ --verbose     # show per-point errors

Directory layout:
  eval/
    001.jpg          # photo of the board
    001.json         # correct position (same format as AI output)
    002.jpg
    002.json
    ...

The JSON files use the same schema the AI returns:
  {
    "board": {"1": [p1, p2], ..., "24": [p1, p2]},
    "bar":   [p1_bar, p2_bar],
    "off":   [p1_off, p2_off]
  }
  (player1_color, player2_color, confidence etc. are optional and ignored)

Outputs:
  - Per-case result (PASS / FAIL + which points were wrong)
  - Summary: accuracy per point, total checker error, overall read accuracy
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

# Allow running from repo root
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import config as cfg
from vision.board_analyzer import analyze_board_with_recheck, build_prompt, validate_result
from vision.board_detector import load_image, detect_and_warp, bgr_to_jpeg_bytes


def score_case(truth: dict, pred: dict) -> dict:
    """Compare predicted vs truth. Returns per-point stats."""
    errors = []
    wrong_pts = []

    for pt in range(1, 25):
        key = str(pt)
        t = [int(x) for x in truth["board"].get(key, [0, 0])]
        p = [int(x) for x in pred["board"].get(key, [0, 0])]
        if t != p:
            wrong_pts.append({"pt": pt, "truth": t, "pred": p})
            errors.append(f"pt{pt}: truth={t} pred={p}")

    t_bar = [int(x) for x in truth.get("bar", [0, 0])]
    p_bar = [int(x) for x in pred.get("bar", [0, 0])]
    if t_bar != p_bar:
        wrong_pts.append({"pt": "bar", "truth": t_bar, "pred": p_bar})
        errors.append(f"bar: truth={t_bar} pred={p_bar}")

    t_off = [int(x) for x in truth.get("off", [0, 0])]
    p_off = [int(x) for x in pred.get("off", [0, 0])]
    if t_off != p_off:
        wrong_pts.append({"pt": "off", "truth": t_off, "pred": p_off})
        errors.append(f"off: truth={t_off} pred={p_off}")

    return {
        "perfect": len(wrong_pts) == 0,
        "wrong_count": len(wrong_pts),
        "wrong": wrong_pts,
        "errors": errors,
    }


def run_eval(eval_dir: Path, verbose: bool, home_corner: str = "bottom-right") -> None:
    app_cfg = cfg.load()
    provider_name = app_cfg.get("provider", "gemini")
    provider_cfg = app_cfg.get(provider_name, {})
    api_key = provider_cfg.get("api_key") or os.environ.get(
        "ANTHROPIC_API_KEY" if provider_name == "anthropic" else "GEMINI_API_KEY", ""
    )
    if not api_key:
        sys.exit(f"No API key for {provider_name} — set it in config.json or env")

    model = provider_cfg.get("model") or cfg.PROVIDER_MODELS.get(provider_name, [""])[0]
    provider = cfg.make_provider(provider_name, api_key, model)
    prompt = build_prompt(home_corner=home_corner)

    cases = sorted(eval_dir.glob("*.jpg"))
    if not cases:
        sys.exit(f"No .jpg files found in {eval_dir}")

    results = []
    for photo_path in cases:
        truth_path = photo_path.with_suffix(".json")
        if not truth_path.exists():
            print(f"  SKIP {photo_path.name} — no matching .json")
            continue

        truth = json.loads(truth_path.read_text())
        image_bytes = photo_path.read_bytes()

        # Preprocess
        img = load_image(image_bytes)
        warped, warp_ok = detect_and_warp(img)
        send_bytes = bgr_to_jpeg_bytes(warped)

        t0 = time.time()
        try:
            pred, val_errors = analyze_board_with_recheck(send_bytes, provider, prompt)
        except Exception as exc:
            print(f"  ERROR {photo_path.name}: {exc}")
            continue
        elapsed = time.time() - t0

        sc = score_case(truth, pred)
        sc["name"] = photo_path.name
        sc["elapsed"] = elapsed
        sc["warp_ok"] = warp_ok
        sc["val_errors"] = val_errors
        sc["confidence"] = pred.get("confidence", "?")
        results.append(sc)

        status = "✓ PASS" if sc["perfect"] else f"✗ FAIL ({sc['wrong_count']} pts wrong)"
        warp_tag = "warped" if warp_ok else "raw"
        print(f"  {status}  {photo_path.name}  [{warp_tag}, {elapsed:.1f}s, {sc['confidence']}]")
        if verbose and not sc["perfect"]:
            for e in sc["errors"]:
                print(f"       {e}")
        if val_errors:
            for e in val_errors:
                print(f"    ⚠️  {e}")

    if not results:
        print("No cases scored.")
        return

    n = len(results)
    perfect = sum(1 for r in results if r["perfect"])
    total_wrong_pts = sum(r["wrong_count"] for r in results)

    print(f"\n{'─'*60}")
    print(f"Results: {perfect}/{n} perfect reads ({100*perfect//n}%)")
    print(f"Total wrong point-slots across all cases: {total_wrong_pts}")
    avg_elapsed = sum(r["elapsed"] for r in results) / n
    print(f"Average time per read: {avg_elapsed:.1f}s")

    # Per-point error breakdown
    pt_errors: dict[str, int] = {}
    for r in results:
        for w in r["wrong"]:
            key = str(w["pt"])
            pt_errors[key] = pt_errors.get(key, 0) + 1

    if pt_errors:
        worst = sorted(pt_errors.items(), key=lambda x: -x[1])[:5]
        print("Most-confused points:", ", ".join(f"pt{k}({v}x)" for k, v in worst))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate board vision accuracy")
    parser.add_argument("eval_dir", help="Directory containing .jpg + .json pairs")
    parser.add_argument("--verbose", "-v", action="store_true", help="Show per-point diffs")
    parser.add_argument("--corner", default="bottom-right",
                        choices=["bottom-right", "bottom-left", "top-right", "top-left"],
                        help="Home corner for P1 (default: bottom-right)")
    args = parser.parse_args()

    run_eval(Path(args.eval_dir), verbose=args.verbose, home_corner=args.corner)
