"""Snapgammon — Flask frontend."""

import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from flask import Flask, render_template, request, jsonify, send_file, abort

import config as cfg
from vision.board_detector import load_image, detect_and_warp, bgr_to_jpeg_bytes, CV2_AVAILABLE
from vision.board_analyzer import (
    analyze_board_with_recheck, build_prompt, classify_error,
    claude_result_to_board, validate_result,
)
from xgid import generate_xgid
from gnubg_id import generate_gnubg_id

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET", os.urandom(24))

app_cfg = cfg.load()
log.info("Config loaded — provider: %s", app_cfg.get("provider"))

DATA_DIR = Path(os.environ.get("SNAPGAMMON_DATA", Path(__file__).parent.parent / "data"))
DATA_DIR.mkdir(exist_ok=True)
log.info("Data directory: %s", DATA_DIR)

# In-memory job state (survives as long as the process is up)
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()

# gnubg engine — one instance per process
_gnubg = None
_gnubg_error = None


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_gnubg(analysis_cfg: dict):
    global _gnubg, _gnubg_error
    if _gnubg is not None:
        return _gnubg, None
    try:
        from analysis.gnubg_engine import GnubgEngine
        log.info("Starting gnubg engine")
        _gnubg = GnubgEngine(
            gnubg_path=analysis_cfg.get("gnubg_path", "gnubg"),
            default_plies=int(analysis_cfg.get("plies", 2)),
        )
        log.info("gnubg engine ready")
        return _gnubg, None
    except Exception as exc:
        log.error("gnubg engine failed to start: %s", exc)
        _gnubg_error = str(exc)
        return None, _gnubg_error


def _provider_ready() -> tuple[str, str, str, str | None]:
    provider_name = app_cfg.get("provider", "gemini")
    provider_cfg = app_cfg.get(provider_name, {})
    api_key = provider_cfg.get("api_key") or os.environ.get(
        "ANTHROPIC_API_KEY" if provider_name == "anthropic" else "GEMINI_API_KEY", ""
    )
    model = provider_cfg.get("model") or cfg.PROVIDER_MODELS.get(provider_name, [""])[0]
    if not api_key:
        return provider_name, "", model, f"No API key for {provider_name}. Edit config.json."
    return provider_name, api_key, model, None


def _job_dir(job_id: str) -> Path:
    return DATA_DIR / job_id


def _update_job(job_id: str, **kwargs) -> None:
    with _jobs_lock:
        _jobs[job_id].update(kwargs)


def _save_meta(job_id: str) -> None:
    """Persist job metadata to disk (excludes raw image bytes)."""
    with _jobs_lock:
        meta = {k: v for k, v in _jobs[job_id].items() if k != "_image_bytes"}
    try:
        (_job_dir(job_id) / "meta.json").write_text(json.dumps(meta, indent=2))
    except Exception as exc:
        log.warning("Failed to save meta for %s: %s", job_id, exc)


# ── Background analysis worker ────────────────────────────────────────────────

def _run_analysis(job_id: str) -> None:
    with _jobs_lock:
        job = _jobs[job_id]
        image_bytes = job["_image_bytes"]
        provider_name = job["provider"]
        api_key = job["api_key"]
        model = job["model"]
        home_corner = job["home_corner"]
        extra_hints = job["extra_hints"]
        preprocess = job["preprocess"]

    job_dir = _job_dir(job_id)
    job_dir.mkdir(exist_ok=True)

    # Preprocess image
    img = load_image(image_bytes)
    if preprocess:
        warped, warp_ok = detect_and_warp(img)
        send_bytes = bgr_to_jpeg_bytes(warped)
        warp_msg = "Board detected and straightened" if warp_ok else "Board outline not found — sent full image"
    else:
        send_bytes = image_bytes
        warp_msg = ""

    # Save the image that was sent to the AI
    try:
        (job_dir / "image.jpg").write_bytes(send_bytes)
    except Exception as exc:
        log.warning("Failed to save image for %s: %s", job_id, exc)

    _update_job(job_id, warp_msg=warp_msg)
    log.info("Job %s: image ready (%d bytes), warp=%s", job_id[:8], len(send_bytes), warp_msg or "off")

    prompt = build_prompt(home_corner=home_corner, extra_hints=extra_hints)

    try:
        provider = cfg.make_provider(provider_name, api_key, model)
    except Exception as exc:
        log.error("Job %s: bad provider config: %s", job_id[:8], exc)
        _update_job(job_id, status="failed", message=str(exc))
        _save_meta(job_id)
        return

    attempt = 0
    while True:
        attempt += 1
        _update_job(job_id, status="running", attempt=attempt,
                    message=f"Calling AI… (attempt {attempt})")
        log.info("Job %s: attempt %d via %s/%s", job_id[:8], attempt, provider_name, model)

        try:
            result, errors = analyze_board_with_recheck(send_bytes, provider, prompt)
            log.info("Job %s: done on attempt %d — confidence=%s errors=%d",
                     job_id[:8], attempt, result.get("confidence"), len(errors))
            _update_job(job_id, status="done", result=result,
                        validation_errors=errors,
                        message="Done" if not errors else f"Done (⚠️ {len(errors)} validation issue(s) — check checker counts)",
                        finished_at=datetime.now().isoformat())
            _save_meta(job_id)
            return

        except ValueError as exc:
            # Non-retryable (bad JSON from provider)
            log.error("Job %s: non-retryable error: %s", job_id[:8], exc)
            _update_job(job_id, status="failed", message=str(exc),
                        finished_at=datetime.now().isoformat())
            _save_meta(job_id)
            return

        except Exception as exc:
            err_type, delay = classify_error(exc)
            log.warning("Job %s attempt %d [%s]: %s — waiting %ds",
                        job_id[:8], attempt, err_type, exc, delay)
            _update_job(job_id, status="retrying",
                        message=f"AI {err_type} — retrying in {delay}s (attempt {attempt})")
            time.sleep(delay)


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/", methods=["GET"])
def index():
    provider_name, _, model, key_error = _provider_ready()
    analysis_cfg = app_cfg.get("analysis", {})
    return render_template("index.html",
        provider=provider_name,
        model=model,
        key_error=key_error,
        cv2_available=CV2_AVAILABLE,
        analysis_enabled=analysis_cfg.get("enabled", False),
        analysis_plies=int(analysis_cfg.get("plies", 2)),
    )


@app.route("/analyze-image", methods=["POST"])
def analyze_image():
    provider_name, api_key, model, key_error = _provider_ready()
    if key_error:
        log.error("No API key: %s", key_error)
        return jsonify(error=key_error), 500

    f = request.files.get("image")
    if not f:
        return jsonify(error="No image uploaded"), 400

    image_bytes = f.read()
    job_id = str(uuid.uuid4())
    log.info("Job %s: created (%d bytes)", job_id[:8], len(image_bytes))

    with _jobs_lock:
        _jobs[job_id] = {
            "job_id": job_id,
            "status": "pending",
            "attempt": 0,
            "message": "Queued",
            "warp_msg": "",
            "result": None,
            "error": None,
            "finished_at": None,
            "created_at": datetime.now().isoformat(),
            "provider": provider_name,
            "model": model,
            "home_corner": request.form.get("home_corner", "bottom-right"),
            "extra_hints": request.form.get("extra_hints", "").strip(),
            "preprocess": request.form.get("preprocess", "true") == "true",
            "api_key": api_key,       # not persisted (stripped in _save_meta)
            "_image_bytes": image_bytes,  # not persisted
        }

    thread = threading.Thread(target=_run_analysis, args=(job_id,), daemon=True)
    thread.start()

    return jsonify(job_id=job_id)


@app.route("/job/<job_id>")
def job_status(job_id):
    with _jobs_lock:
        job = _jobs.get(job_id)

    if job is None:
        # Try loading from disk (process restarted)
        meta_path = _job_dir(job_id) / "meta.json"
        if meta_path.exists():
            job = json.loads(meta_path.read_text())
        else:
            return jsonify(error="Job not found"), 404

    return jsonify({k: v for k, v in job.items()
                    if k not in ("api_key", "_image_bytes")})


@app.route("/job/<job_id>/image")
def job_image(job_id):
    path = _job_dir(job_id) / "image.jpg"
    if not path.exists():
        abort(404)
    return send_file(path, mimetype="image/jpeg")


@app.route("/generate-ids", methods=["POST"])
def generate_ids():
    data = request.get_json()
    result = data["result"]
    form = data["form"]

    i_am_p1 = form["your_color"] == "p1"
    i_am_on_roll = form["whos_turn"] == "me"
    player_is_p1 = i_am_p1 if i_am_on_roll else not i_am_p1

    board = claude_result_to_board(result, player_is_p1=player_is_p1)

    cube_owner_raw = form["cube_owner"]
    if cube_owner_raw == "center":
        cube_owner = 0
    elif cube_owner_raw == "me":
        cube_owner = 1 if i_am_on_roll else -1
    else:
        cube_owner = -1 if i_am_on_roll else 1

    dice_input = form.get("dice", "").strip()
    dice = dice_input if (dice_input.isdigit() and len(dice_input) == 2) else "00"

    my_score = int(form.get("my_score", 0))
    opp_score = int(form.get("opp_score", 0))
    p1_score, p2_score = (my_score, opp_score) if i_am_on_roll else (opp_score, my_score)

    match = {
        "cube_value": int(form.get("cube_value", 1)),
        "cube_owner": cube_owner,
        "turn": 1,
        "dice": dice,
        "p1_score": p1_score,
        "p2_score": p2_score,
        "is_crawford": form.get("is_crawford", False),
        "match_length": int(form.get("match_length", 0)),
    }

    xgid = generate_xgid(board, match)
    gnubg_id = generate_gnubg_id(board, match)
    log.info("Generated XGID: %s", xgid)
    response = {"xgid": xgid, "gnubg_id": gnubg_id}

    analysis_cfg = app_cfg.get("analysis", {})
    if data.get("analysis_enabled") and dice != "00":
        plies = int(data.get("analysis_plies", analysis_cfg.get("plies", 2)))
        engine, err = _get_gnubg(analysis_cfg)
        if err:
            response["gnubg_error"] = err
        elif engine:
            try:
                log.info("Running gnubg analysis (plies=%d)", plies)
                analysis = engine.analyze(gnubg_id, plies=plies)
                log.info("gnubg returned %d moves", len(analysis.moves))
                response["moves"] = [
                    {"rank": m.rank, "notation": m.notation, "equity": m.equity}
                    for m in analysis.moves[:5]
                ]
                response["cube_action"] = analysis.cube_action
            except Exception as exc:
                log.error("gnubg error: %s", exc)
                msg = str(exc) or type(exc).__name__
                response["gnubg_error"] = msg

    return jsonify(response)


@app.route("/history")
def history():
    jobs = []
    for d in sorted(DATA_DIR.iterdir(), reverse=True):
        meta_path = d / "meta.json"
        if not meta_path.exists():
            continue
        try:
            meta = json.loads(meta_path.read_text())
            if meta.get("status") == "done":
                jobs.append(meta)
        except Exception:
            continue
    analysis_cfg = app_cfg.get("analysis", {})
    return render_template("history.html", jobs=jobs[:50],
        analysis_enabled=analysis_cfg.get("enabled", False),
        analysis_plies=int(analysis_cfg.get("plies", 2)),
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    log.info("Starting on port %d", port)
    app.run(host="0.0.0.0", port=port)
