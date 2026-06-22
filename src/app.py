"""Snapgammon — Flask frontend.

Production notes:
- Single-process, multi-threaded (waitress). In-memory job state (_jobs) is
  shared across threads but NOT across processes, so run ONE process with
  multiple threads. Horizontal scaling would require shared state (e.g. Redis).
- Jobs are capped in memory (LRU-evicted) and on disk (oldest pruned).
- Uploads are size-capped via MAX_CONTENT_LENGTH.
"""

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, render_template, request, jsonify, send_file, abort, redirect, session, url_for

import config as cfg
from vision.board_detector import load_image, detect_and_warp, bgr_to_jpeg_bytes, CV2_AVAILABLE
from vision.board_analyzer import (
    analyze_board_with_recheck, build_prompt, classify_error,
    claude_result_to_board, validate_result,
)
from xgid import generate_xgid, decode_xgid, flip_board
from gnubg_id import generate_gnubg_id, decode_gnubg_id

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

# ── Tunables (override via env) ─────────────────────────────────────────────────
MAX_UPLOAD_MB        = int(os.environ.get("SNAPGAMMON_MAX_UPLOAD_MB", 25))
MAX_JOBS_IN_MEMORY   = int(os.environ.get("SNAPGAMMON_MAX_JOBS_MEM", 500))
MAX_JOB_DIRS_ON_DISK = int(os.environ.get("SNAPGAMMON_MAX_JOB_DIRS", 2000))
MAX_AI_ATTEMPTS      = int(os.environ.get("SNAPGAMMON_MAX_AI_ATTEMPTS", 20))
GNUBG_CONCURRENCY    = int(os.environ.get("SNAPGAMMON_GNUBG_CONCURRENCY", 2))
GNUBG_WAIT_TIMEOUT   = int(os.environ.get("SNAPGAMMON_GNUBG_WAIT", 30))
# Per-IP rate limit on /analyze-image: max N requests per window (seconds).
RATE_LIMIT_REQUESTS  = int(os.environ.get("SNAPGAMMON_RATE_LIMIT_REQUESTS", 10))
RATE_LIMIT_WINDOW    = int(os.environ.get("SNAPGAMMON_RATE_LIMIT_WINDOW", 60))

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET") or os.urandom(24)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)

if not os.environ.get("FLASK_SECRET"):
    log.warning("FLASK_SECRET not set — using a random key (sessions reset on restart)")

app_cfg = cfg.load()
log.info("Config loaded — provider: %s", app_cfg.get("provider"))

DATA_DIR = Path(os.environ.get("SNAPGAMMON_DATA", Path(__file__).parent.parent / "data"))
DATA_DIR.mkdir(exist_ok=True)
log.info("Data directory: %s", DATA_DIR)

# In-memory job state — OrderedDict for LRU-style eviction. Thread-shared.
_jobs: "OrderedDict[str, dict]" = OrderedDict()
_jobs_lock = threading.Lock()
# Serialises read-modify-write of on-disk meta.json so concurrent writers
# (analysis worker + a save-corrections POST) can't clobber each other.
_meta_lock = threading.Lock()

# Cap concurrent gnubg subprocesses so a burst can't fork-bomb the host.
_gnubg_sem = threading.Semaphore(GNUBG_CONCURRENCY)
_gnubg = None
_gnubg_lock = threading.Lock()

# Serialise rollout background jobs — one at a time to avoid CPU storms.
_rollout_sem = threading.Semaphore(1)
_rollout_threads: dict = {}
_rollout_lock = threading.Lock()

# Per-IP rate limiting: maps IP → deque of request timestamps (sliding window).
_rate_limit: dict[str, "collections.deque[float]"] = {}
_rate_limit_lock = threading.Lock()
import collections as _collections


def _check_rate_limit(ip: str) -> bool:
    """Return True if the request is allowed, False if the IP is over the limit."""
    now = time.monotonic()
    cutoff = now - RATE_LIMIT_WINDOW
    with _rate_limit_lock:
        dq = _rate_limit.get(ip)
        if dq is None:
            dq = _collections.deque()
            _rate_limit[ip] = dq
        # Evict timestamps outside the sliding window.
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= RATE_LIMIT_REQUESTS:
            return False
        dq.append(now)
        # Bound memory: if the table has grown enormous, drop the oldest half.
        if len(_rate_limit) > 50_000:
            for old_ip in list(_rate_limit.keys())[:25_000]:
                _rate_limit.pop(old_ip, None)
    return True


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _format_board(result: dict) -> str:
    """Human-readable dump of what the model read — logged so positions are visible
    without decoding an XGID by hand."""
    board = result.get("board", {})
    bar = result.get("bar", [0, 0])
    off = result.get("off", [0, 0])
    lines = [f"  P1=white  P2=black  dice={result.get('dice')!r} "
             f"cube={result.get('cube')} owner={result.get('cube_owner')}"]
    occupied = []
    for i in range(1, 25):
        c1, c2 = (board.get(str(i)) or [0, 0])[:2]
        if c1:
            occupied.append(f"pt{i}={c1}×P1")
        if c2:
            occupied.append(f"pt{i}={c2}×P2")
    lines.append("  " + ("  ".join(occupied) if occupied else "(no checkers!)"))
    tot1 = sum((board.get(str(i)) or [0, 0])[0] for i in range(1, 25)) + (bar[0] if bar else 0)
    tot2 = sum((board.get(str(i)) or [0, 0])[1] for i in range(1, 25)) + (bar[1] if bar else 0)
    lines.append(f"  bar=[{bar[0]},{bar[1]}]  off=[{off[0]},{off[1]}]  "
                 f"visible: P1={tot1} P2={tot2} (each should be 15)")
    return "\n".join(lines)


def _safe_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _is_valid_job_id(job_id: str) -> bool:
    return bool(_UUID_RE.match(job_id or ""))


def _get_gnubg(analysis_cfg: dict):
    """Lazily create the (stateless) gnubg engine wrapper. Thread-safe."""
    global _gnubg
    if _gnubg is not None:
        return _gnubg, None
    with _gnubg_lock:
        if _gnubg is not None:
            return _gnubg, None
        try:
            from analysis.gnubg_engine import GnubgEngine
            log.info("Starting gnubg engine")
            _gnubg = GnubgEngine(
                gnubg_path=analysis_cfg.get("gnubg_path", "gnubg"),
                default_plies=int(analysis_cfg.get("plies", 4)),
            )
            log.info("gnubg engine ready")
            return _gnubg, None
        except Exception as exc:
            log.error("gnubg engine failed to start: %s", exc)
            return None, str(exc)


def _build_gnubg_id_from_meta(meta: dict) -> str:
    """Re-derive the gnubg ID from stored result+form data."""
    result = meta.get("result") or {}
    form   = meta.get("form")   or {}
    i_am_on_roll = form.get("whos_turn") == "me"
    board = claude_result_to_board(result, player_is_p1=i_am_on_roll)

    cube_owner_raw = form.get("cube_owner", "center")
    if cube_owner_raw == "center":
        cube_owner = 0
    elif cube_owner_raw == "me":
        cube_owner = 1 if i_am_on_roll else -1
    else:
        cube_owner = -1 if i_am_on_roll else 1

    cube_value = _safe_int(form.get("cube_value"), 1) or 1
    if cube_owner == 0:
        cube_value = 1

    dice_input = str(form.get("dice", "")).strip()
    dice = dice_input if (dice_input.isdigit() and len(dice_input) == 2) else "00"

    my_score  = _safe_int(form.get("my_score"), 0)
    opp_score = _safe_int(form.get("opp_score"), 0)
    p1_score, p2_score = (my_score, opp_score) if i_am_on_roll else (opp_score, my_score)

    match = {
        "cube_value":   cube_value,
        "cube_owner":   cube_owner,
        "turn":         1,
        "dice":         dice,
        "p1_score":     max(0, p1_score),
        "p2_score":     max(0, p2_score),
        "is_crawford":  bool(form.get("is_crawford", False)),
        "is_jacoby":    bool(form.get("is_jacoby", False)),
        "match_length": max(0, _safe_int(form.get("match_length"), 0)),
    }
    return generate_gnubg_id(board, match)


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
    """Update a job in place. No-op if the job was evicted."""
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is not None:
            job.update(kwargs)
            _jobs.move_to_end(job_id)


def _evict_jobs_locked() -> None:
    """Drop oldest TERMINAL jobs from memory once over capacity.

    Caller must hold _jobs_lock. In-flight jobs (pending/running/retrying) are
    never evicted; their metadata persists on disk for /job and /history.
    """
    if len(_jobs) <= MAX_JOBS_IN_MEMORY:
        return
    terminal = {"done", "failed"}
    for jid in list(_jobs.keys()):
        if len(_jobs) <= MAX_JOBS_IN_MEMORY:
            break
        if _jobs[jid].get("status") in terminal:
            del _jobs[jid]


def _prune_job_dirs() -> None:
    """Keep only the newest MAX_JOB_DIRS_ON_DISK job directories."""
    try:
        dirs = [d for d in DATA_DIR.iterdir() if d.is_dir() and _is_valid_job_id(d.name)]
        if len(dirs) <= MAX_JOB_DIRS_ON_DISK:
            return
        dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
        for d in dirs[MAX_JOB_DIRS_ON_DISK:]:
            for f in d.iterdir():
                try:
                    f.unlink()
                except OSError:
                    pass
            try:
                d.rmdir()
            except OSError:
                pass
    except Exception as exc:
        log.warning("Job dir prune failed: %s", exc)


def _save_meta(job_id: str) -> None:
    """Persist job metadata to disk atomically (excludes secrets / image bytes)."""
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        meta = {k: v for k, v in job.items() if k not in ("_image_bytes", "api_key")}
    try:
        target = _job_dir(job_id) / "meta.json"
        tmp = target.with_suffix(".json.tmp")
        with _meta_lock:
            tmp.write_text(json.dumps(meta, indent=2))
            tmp.replace(target)  # atomic — readers never see a partial file
    except Exception as exc:
        log.warning("Failed to save meta for %s: %s", job_id, exc)


# ── Background analysis worker ────────────────────────────────────────────────

def _run_rollout(job_id: str) -> None:
    """Background worker: run gnubg rollout and persist results."""
    meta_path = _job_dir(job_id) / "meta.json"

    def _update(fields: dict) -> None:
        with _meta_lock:
            try:
                meta = json.loads(meta_path.read_text())
                meta.update(fields)
                tmp = meta_path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(meta, indent=2))
                tmp.replace(meta_path)
            except Exception as exc:
                log.warning("rollout meta write failed for %s: %s", job_id[:8], exc)
        with _jobs_lock:
            job = _jobs.get(job_id)
            if job is not None:
                job.update(fields)

    # Wait for a free slot — other rollouts run first
    if not _rollout_sem.acquire(timeout=24 * 3600):
        _update({"rollout_status": "failed"})
        return
    try:
        _update({"rollout_status": "running", "rollout_started_at": _now()})

        with _meta_lock:
            try:
                meta = json.loads(meta_path.read_text())
            except Exception:
                _update({"rollout_status": "failed"})
                return

        trials = int(meta.get("rollout_trials", 10368))
        top_n = meta.get("rollout_top_n")
        top_n = int(top_n) if top_n is not None else 3
        gnubg_id = meta.get("gnubg_id") or ""
        if not gnubg_id:
            try:
                gnubg_id = _build_gnubg_id_from_meta(meta)
            except Exception as exc:
                log.warning("rollout: could not build gnubg_id for %s: %s", job_id[:8], exc)
                _update({"rollout_status": "failed"})
                return

        engine, err = _get_gnubg(app_cfg.get("analysis", {}))
        if err or not engine:
            _update({"rollout_status": "failed"})
            return

        analysis = engine.rollout(gnubg_id, trials=trials, timeout=7200, top_n=top_n)

        rollout = {
            "moves": [
                {"rank": m.rank, "notation": m.notation, "equity": m.equity,
                 "probabilities": m.probabilities, "std_error": m.std_error}
                for m in analysis.moves[:10]
            ],
            "cube_action":     analysis.cube_action,
            "cube_equities":   [{"rank": e.rank, "action": e.action, "equity": e.equity}
                                 for e in analysis.cube_equities],
            "cubeless_equity": analysis.cubeless_equity,
            "win_probs":       analysis.win_probs,
            "trials":          trials,
            "analyzed_at":     _now(),
        }
        _update({"rollout_status": "done", "rollout_finished_at": _now(), "rollout": rollout})
        log.info("Job %s: rollout complete (%d moves, %d trials)", job_id[:8], len(analysis.moves), trials)

    except Exception as exc:
        log.error("Rollout failed for %s: %s", job_id[:8], exc)
        _update({"rollout_status": "failed"})
    finally:
        _rollout_sem.release()
        with _rollout_lock:
            _rollout_threads.pop(job_id, None)


def _run_analysis(job_id: str) -> None:
    """Worker thread. Wrapped so it ALWAYS leaves the job in a terminal state."""
    try:
        _do_analysis(job_id)
    except Exception as exc:
        # Last-resort safety net: never let a job hang in a non-terminal state.
        log.exception("Job %s: unhandled worker error", job_id[:8])
        _update_job(job_id, status="failed",
                    message="Internal error while analyzing the image. Please try again.",
                    finished_at=_now())
        _save_meta(job_id)
    finally:
        # Free the image bytes from memory regardless of outcome.
        with _jobs_lock:
            job = _jobs.get(job_id)
            if job is not None:
                job.pop("_image_bytes", None)


def _do_analysis(job_id: str) -> None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        image_bytes = job["_image_bytes"]
        provider_name = job["provider"]
        api_key = job["api_key"]
        model = job["model"]
        home_corner = job["home_corner"]
        extra_hints = job["extra_hints"]
        preprocess = job["preprocess"]

    job_dir = _job_dir(job_id)
    job_dir.mkdir(exist_ok=True)

    # Preprocess image — guarded: a bad/corrupt upload must fail cleanly.
    try:
        img = load_image(image_bytes)
        if preprocess:
            warped, warp_ok = detect_and_warp(img)
            send_bytes = bgr_to_jpeg_bytes(warped)
            warp_msg = ("Board detected and straightened" if warp_ok
                        else "Board outline not found — sent full image")
        else:
            send_bytes = image_bytes
            warp_msg = ""
    except Exception as exc:
        log.warning("Job %s: cannot decode image: %s", job_id[:8], exc)
        _update_job(job_id, status="failed",
                    message="That file doesn't look like a readable image. Try another photo.",
                    finished_at=_now())
        _save_meta(job_id)
        return

    # Save the ORIGINAL upload as the display image (history/lightbox show the
    # whole photo). If we warped, also keep the cropped version that was actually
    # sent to the AI, for debugging.
    try:
        (job_dir / "image.jpg").write_bytes(image_bytes)
        if preprocess and send_bytes is not image_bytes:
            (job_dir / "warped.jpg").write_bytes(send_bytes)
    except Exception as exc:
        log.warning("Failed to save image for %s: %s", job_id, exc)

    _update_job(job_id, warp_msg=warp_msg)
    log.info("Job %s: image ready (%d bytes), warp=%s",
             job_id[:8], len(send_bytes), warp_msg or "off")

    prompt = build_prompt(home_corner=home_corner, extra_hints=extra_hints)

    try:
        provider = cfg.make_provider(provider_name, api_key, model)
    except Exception as exc:
        log.error("Job %s: bad provider config: %s", job_id[:8], exc)
        _update_job(job_id, status="failed",
                    message="Analyzer is misconfigured. Contact support.",
                    finished_at=_now())
        _save_meta(job_id)
        return

    for attempt in range(1, MAX_AI_ATTEMPTS + 1):
        _update_job(job_id, status="running", attempt=attempt,
                    message=f"Calling AI… (attempt {attempt})")
        log.info("Job %s: attempt %d/%d via %s/%s",
                 job_id[:8], attempt, MAX_AI_ATTEMPTS, provider_name, model)

        try:
            result, errors = analyze_board_with_recheck(send_bytes, provider, prompt)
            log.info("Job %s: done on attempt %d — confidence=%s errors=%d",
                     job_id[:8], attempt, result.get("confidence"), len(errors))
            log.info("Job %s: model read →\n%s", job_id[:8], _format_board(result))
            _update_job(
                job_id, status="done", result=result, validation_errors=errors,
                message="Done" if not errors
                        else f"Done (⚠️ {len(errors)} validation issue(s) — check checker counts)",
                finished_at=_now(),
            )
            _save_meta(job_id)
            return

        except ValueError as exc:
            log.error("Job %s: non-retryable error: %s", job_id[:8], exc)
            _update_job(job_id, status="failed",
                        message="The AI response could not be read. Please try again.",
                        finished_at=_now())
            _save_meta(job_id)
            return

        except Exception as exc:
            err_type, delay = classify_error(exc)
            if attempt >= MAX_AI_ATTEMPTS:
                log.error("Job %s: giving up after %d attempts [%s]: %s",
                          job_id[:8], attempt, err_type, exc)
                _update_job(job_id, status="failed",
                            message=f"AI unavailable ({err_type}) after {attempt} attempts. Please try again later.",
                            finished_at=_now())
                _save_meta(job_id)
                return
            log.warning("Job %s attempt %d [%s]: %s — waiting %ds",
                        job_id[:8], attempt, err_type, exc, delay)
            _update_job(job_id, status="retrying",
                        message=f"AI {err_type} — retrying in {delay}s (attempt {attempt})")
            time.sleep(delay)


# ── Auth ─────────────────────────────────────────────────────────────────────

_AUTH_PASSWORD = app_cfg.get("password", "")

_PUBLIC_ENDPOINTS = {"login", "healthz", "static"}

@app.before_request
def require_login():
    if not _AUTH_PASSWORD:
        return  # no password configured — open access
    if request.endpoint in _PUBLIC_ENDPOINTS:
        return
    if not session.get("authenticated"):
        return redirect(url_for("login", next=request.path))

@app.route("/login", methods=["GET", "POST"])
def login():
    if not _AUTH_PASSWORD:
        return redirect(url_for("index"))
    error = None
    if request.method == "POST":
        if request.form.get("password") == _AUTH_PASSWORD:
            session["authenticated"] = True
            session.permanent = True
            return redirect(request.args.get("next") or url_for("index"))
        error = "Wrong password."
    return render_template("login.html", error=error)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/healthz")
def healthz():
    return jsonify(status="ok", jobs_in_memory=len(_jobs))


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
        analysis_plies=int(analysis_cfg.get("plies", 4)),
    )


@app.route("/edit/<job_id>")
def edit_position(job_id):
    if not _is_valid_job_id(job_id):
        return redirect("/")
    meta_path = _job_dir(job_id) / "meta.json"
    if not meta_path.exists():
        return redirect("/")
    try:
        meta = json.loads(meta_path.read_text())
    except (json.JSONDecodeError, OSError):
        return redirect("/")
    if meta.get("status") != "done" or not meta.get("result"):
        return redirect("/")
    analysis_cfg = app_cfg.get("analysis", {})
    return render_template("edit.html", job=meta,
        analysis_enabled=analysis_cfg.get("enabled", False),
        analysis_plies=int(analysis_cfg.get("plies", 4)),
    )


@app.route("/new-manual", methods=["POST"])
def new_manual():
    """Create an empty job for manual position entry (no image, no AI)."""
    job_id = str(uuid.uuid4())
    job_dir = _job_dir(job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    empty_result = {
        "board": {str(i): [0, 0] for i in range(1, 25)},
        "bar": [0, 0], "off": [0, 0], "confidence": "manual",
    }
    meta = {
        "job_id": job_id, "status": "done",
        "created_at": _now(), "provider": "manual", "model": "manual",
        "home_corner": "bottom-right", "extra_hints": "",
        "result": empty_result,
    }
    (job_dir / "meta.json").write_text(json.dumps(meta, indent=2))
    with _jobs_lock:
        _jobs[job_id] = meta.copy()
        _evict_jobs_locked()
    _prune_job_dirs()
    return jsonify(job_id=job_id)


@app.route("/analyze-image", methods=["POST"])
def analyze_image():
    client_ip = request.headers.get("X-Forwarded-For", request.remote_addr or "unknown")
    client_ip = client_ip.split(",")[0].strip()  # leftmost address from proxy chain
    if not _check_rate_limit(client_ip):
        log.warning("Rate limit exceeded for IP %s", client_ip)
        return jsonify(
            error=f"Too many requests — please wait before submitting another photo "
                  f"(limit: {RATE_LIMIT_REQUESTS} per {RATE_LIMIT_WINDOW}s)"
        ), 429

    provider_name, api_key, model, key_error = _provider_ready()
    if key_error:
        log.error("No API key configured")
        return jsonify(error="Image analysis is temporarily unavailable."), 503

    f = request.files.get("image")
    if not f or not f.filename:
        return jsonify(error="No image uploaded"), 400

    image_bytes = f.read()
    if not image_bytes:
        return jsonify(error="Uploaded file is empty"), 400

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
            "validation_errors": [],
            "finished_at": None,
            "created_at": _now(),
            "provider": provider_name,
            "model": model,
            "home_corner": request.form.get("home_corner", "bottom-right"),
            "extra_hints": request.form.get("extra_hints", "").strip()[:500],
            "preprocess": request.form.get("preprocess", "true") == "true",
            "api_key": api_key,           # stripped before persistence
            "_image_bytes": image_bytes,  # freed after the worker runs
        }
        _evict_jobs_locked()

    threading.Thread(target=_run_analysis, args=(job_id,), daemon=True).start()
    _prune_job_dirs()
    return jsonify(job_id=job_id)


@app.route("/job/<job_id>")
def job_status(job_id):
    if not _is_valid_job_id(job_id):
        return jsonify(error="Invalid job id"), 400

    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is not None:
            job = dict(job)  # snapshot under lock

    if job is None:
        meta_path = _job_dir(job_id) / "meta.json"
        if meta_path.exists():
            try:
                job = json.loads(meta_path.read_text())
            except (json.JSONDecodeError, OSError):
                return jsonify(error="Job metadata is unavailable"), 500
        else:
            return jsonify(error="Job not found"), 404

    return jsonify({k: v for k, v in job.items()
                    if k not in ("api_key", "_image_bytes")})


@app.route("/job/<job_id>/result", methods=["POST"])
def job_save_result(job_id):
    """Persist a hand-corrected board to the job's meta.json (no AI rerun)."""
    if not _is_valid_job_id(job_id):
        return jsonify(error="Invalid job id"), 400

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("board"), dict):
        return jsonify(error="Missing or malformed position data"), 400

    # Keep only the known result fields — never trust the client with arbitrary keys.
    allowed = ("player1_color", "player2_color", "confidence",
               "dice", "cube", "cube_owner", "board", "bar", "off")
    result = {k: data[k] for k in allowed if k in data}
    name  = str(data.get("name",  "")).strip()[:80]
    notes = str(data.get("notes", "")).strip()[:1000]

    # Match settings (dice/cube/perspective/scores) — keep only known keys.
    form_in = data.get("form") if isinstance(data.get("form"), dict) else {}
    form_keys = ("your_color", "whos_turn", "cube_owner", "cube_value",
                 "my_score", "opp_score", "match_length", "dice", "is_crawford", "is_jacoby")
    form = {k: form_in[k] for k in form_keys if k in form_in}

    meta_path = _job_dir(job_id) / "meta.json"
    if not meta_path.exists():
        return jsonify(error="Job not found"), 404

    # Lock the whole read-modify-write so it can't race the analysis worker.
    with _meta_lock:
        try:
            meta = json.loads(meta_path.read_text())
        except (json.JSONDecodeError, OSError):
            return jsonify(error="Job metadata is unavailable"), 500

        # Canonical, portable position record — the IDs encode board+cube+dice+
        # scores+turn. Stored alongside the structured data the editor uses.
        new_gnubg_id = str(data.get("gnubg_id", ""))[:120]
        old_gnubg_id = meta.get("gnubg_id", "")
        # If the position itself changed, any cached analysis/rollout is now for
        # a different board — drop it so a fresh request re-runs gnubg rather
        # than returning stale results.
        if new_gnubg_id and new_gnubg_id != old_gnubg_id:
            for stale in ("analysis", "rollout", "rollout_status",
                          "rollout_trials", "rollout_top_n", "rollout_queued_at",
                          "rollout_started_at", "rollout_finished_at"):
                meta.pop(stale, None)

        meta["result"] = result
        meta["name"] = name
        meta["notes"] = notes
        meta["form"] = form
        meta["xgid"] = str(data.get("xgid", ""))[:120]
        meta["gnubg_id"] = new_gnubg_id
        meta["corrected"] = True
        meta["corrected_at"] = _now()

        try:
            tmp = meta_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(meta, indent=2))
            tmp.replace(meta_path)
        except OSError as exc:
            log.warning("Failed to save corrected result for %s: %s", job_id[:8], exc)
            return jsonify(error="Could not save your corrections"), 500

    # Keep an in-memory job (if still resident) in sync.
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is not None:
            job["result"] = result
            job["corrected"] = True
            if new_gnubg_id and new_gnubg_id != old_gnubg_id:
                for stale in ("analysis", "rollout", "rollout_status",
                              "rollout_trials", "rollout_queued_at",
                              "rollout_started_at", "rollout_finished_at"):
                    job.pop(stale, None)

    log.info("Job %s: corrections saved", job_id[:8])
    return jsonify(ok=True)


@app.route("/job/<job_id>/analysis", methods=["POST"])
def job_save_analysis(job_id):
    """Persist gnubg analysis results to the job's meta.json."""
    if not _is_valid_job_id(job_id):
        return jsonify(error="Invalid job id"), 400

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Invalid data"), 400

    allowed = ("dice", "plies", "moves", "cube_action", "cube_equities",
               "cubeless_equity", "cubeless_plies", "win_probs", "analyzed_at")
    analysis = {k: data[k] for k in allowed if k in data}

    meta_path = _job_dir(job_id) / "meta.json"
    if not meta_path.exists():
        return jsonify(error="Job not found"), 404

    with _meta_lock:
        try:
            meta = json.loads(meta_path.read_text())
        except (json.JSONDecodeError, OSError):
            return jsonify(error="Job metadata is unavailable"), 500

        meta["analysis"] = analysis
        try:
            tmp = meta_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(meta, indent=2))
            tmp.replace(meta_path)
        except OSError as exc:
            log.warning("Failed to save analysis for %s: %s", job_id[:8], exc)
            return jsonify(error="Could not save analysis"), 500

    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is not None:
            job["analysis"] = analysis

    return jsonify(ok=True)


@app.route("/job/<job_id>/rollout", methods=["POST"])
def job_start_rollout(job_id):
    """Queue a gnubg rollout for a saved position."""
    if not _is_valid_job_id(job_id):
        return jsonify(error="Invalid job id"), 400
    analysis_cfg = app_cfg.get("analysis", {})
    if not analysis_cfg.get("enabled"):
        return jsonify(error="Analysis not enabled"), 400

    meta_path = _job_dir(job_id) / "meta.json"
    if not meta_path.exists():
        return jsonify(error="Job not found"), 404

    with _meta_lock:
        try:
            meta = json.loads(meta_path.read_text())
        except Exception:
            return jsonify(error="Could not read job"), 500

    current = meta.get("rollout_status")
    if current in ("pending", "running"):
        return jsonify(status=current)
    if current == "done":
        return jsonify(status="done", rollout=meta.get("rollout"))

    # Need at least a result+form or a stored gnubg_id to roll out
    if not meta.get("gnubg_id") and not (meta.get("result") and meta.get("form")):
        return jsonify(error="No position data — open and save the position first"), 400

    data = request.get_json(silent=True) or {}
    # Default 10368 = 1296 × 8 — a multiple of 1296 so quasi-random dice rotate
    # evenly. Plenty of precision with variance reduction + JSD stop on.
    trials = min(max(_safe_int(data.get("trials"), 10368), 1296), 1000000)
    top_n_raw = data.get("top_n")
    top_n = min(max(int(top_n_raw), 1), 16) if top_n_raw is not None else 3

    with _meta_lock:
        meta = json.loads(meta_path.read_text())
        meta["rollout_status"] = "pending"
        meta["rollout_trials"] = trials
        meta["rollout_top_n"] = top_n
        meta["rollout_queued_at"] = _now()
        tmp = meta_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta, indent=2))
        tmp.replace(meta_path)
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is not None:
            job["rollout_status"] = "pending"
            job["rollout_trials"] = trials
            job["rollout_top_n"] = top_n

    with _rollout_lock:
        if job_id not in _rollout_threads:
            t = threading.Thread(target=_run_rollout, args=(job_id,), daemon=True)
            _rollout_threads[job_id] = t
            t.start()
            log.info("Job %s: rollout queued (%d trials)", job_id[:8], trials)

    return jsonify(status="pending")


@app.route("/job/<job_id>/rollout-status")
def job_rollout_status(job_id):
    """Return current rollout status for a job."""
    if not _is_valid_job_id(job_id):
        return jsonify(error="Invalid job id"), 400

    with _jobs_lock:
        job = _jobs.get(job_id)
    if job is not None:
        return jsonify(status=job.get("rollout_status", "none"),
                       rollout=job.get("rollout"))

    meta_path = _job_dir(job_id) / "meta.json"
    if not meta_path.exists():
        return jsonify(error="Job not found"), 404
    try:
        meta = json.loads(meta_path.read_text())
    except Exception:
        return jsonify(error="Could not read job"), 500
    return jsonify(status=meta.get("rollout_status", "none"),
                   rollout=meta.get("rollout"))


@app.route("/job/<job_id>", methods=["DELETE"])
def job_delete(job_id):
    if not _is_valid_job_id(job_id):
        return jsonify(error="Invalid job id"), 400

    with _jobs_lock:
        _jobs.pop(job_id, None)

    job_dir = _job_dir(job_id)
    try:
        if job_dir.exists():
            shutil.rmtree(job_dir)
    except OSError as exc:
        log.warning("Failed to delete job %s on disk: %s", job_id[:8], exc)
        return jsonify(error="Could not delete this item"), 500

    log.info("Job %s: deleted", job_id[:8])
    return jsonify(ok=True)


@app.route("/job/<job_id>/image")
def job_image(job_id):
    if not _is_valid_job_id(job_id):
        abort(404)
    path = _job_dir(job_id) / "image.jpg"
    if not path.exists():
        abort(404)
    return send_file(path, mimetype="image/jpeg")


def _board26_to_result(board: list[int]) -> dict:
    """Convert 26-element board (positive=White) to the UI result dict."""
    result_board = {}
    for i in range(1, 25):
        result_board[str(i)] = [max(0, board[i]), max(0, -board[i])]
    w_bar = max(0,  board[0])
    b_bar = max(0, -board[25])
    w_vis = sum(result_board[str(i)][0] for i in range(1, 25)) + w_bar
    b_vis = sum(result_board[str(i)][1] for i in range(1, 25)) + b_bar
    return {
        "board": result_board,
        "bar":  [w_bar, b_bar],
        "off":  [max(0, 15 - w_vis), max(0, 15 - b_vis)],
        "confidence": "imported",
    }


def _match_to_form(match: dict, on_roll_is_white: bool) -> dict:
    """Convert decoded match dict to the UI form dict."""
    co = match.get("cube_owner", 0)  # -1/0/1 relative to on-roll player
    if co == 0:
        cube_owner_form = "center"
    elif co == 1:
        cube_owner_form = "me" if on_roll_is_white else "opp"
    else:
        cube_owner_form = "opp" if on_roll_is_white else "me"

    p1 = match.get("p1_score", 0)   # on-roll player's score
    p2 = match.get("p2_score", 0)   # opponent's score
    return {
        "whos_turn":    "me"  if on_roll_is_white else "opp",
        "cube_owner":   cube_owner_form,
        "cube_value":   max(1, match.get("cube_value", 1)),
        "my_score":     p1 if on_roll_is_white else p2,
        "opp_score":    p2 if on_roll_is_white else p1,
        "match_length": match.get("match_length", 0),
        "dice":         match.get("dice", "00"),
        "is_crawford":  match.get("is_crawford", False),
        "is_jacoby":    match.get("is_jacoby", False),
    }


@app.route("/decode-id", methods=["POST"])
def decode_id():
    """Parse an XGID or GNU BG position string, create a job, return its id."""
    data = request.get_json(silent=True)
    id_str = str(data.get("id", "")).strip() if isinstance(data, dict) else ""
    if not id_str:
        return jsonify(error="No ID provided"), 400

    try:
        if id_str.upper().startswith("XGID"):
            board, match = decode_xgid(id_str)
            on_roll_is_white = match.get("turn", 1) >= 0
        else:
            board, match = decode_gnubg_id(id_str)
            on_roll_is_white = True  # our encoding convention

        # Convert to White-positive perspective for the UI
        if not on_roll_is_white:
            board = flip_board(board)

        result = _board26_to_result(board)
        form   = _match_to_form(match, on_roll_is_white)
    except Exception as exc:
        log.warning("decode-id failed for %r: %s", id_str[:40], exc)
        return jsonify(error=f"Could not parse ID: {exc}"), 400

    job_id  = str(uuid.uuid4())
    job_dir = _job_dir(job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "job_id": job_id, "status": "done",
        "created_at": _now(), "provider": "import", "model": "import",
        "home_corner": "bottom-right", "extra_hints": "",
        "result": result, "form": form,
    }
    (job_dir / "meta.json").write_text(json.dumps(meta, indent=2))
    with _jobs_lock:
        _jobs[job_id] = meta.copy()
        _evict_jobs_locked()
    _prune_job_dirs()
    log.info("Imported position from ID, job %s", job_id[:8])
    return jsonify(job_id=job_id)


@app.route("/generate-ids", methods=["POST"])
def generate_ids():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Invalid request body"), 400

    result = data.get("result")
    form = data.get("form")
    if not isinstance(result, dict) or not isinstance(result.get("board"), dict) \
            or not isinstance(form, dict):
        return jsonify(error="Missing or malformed position data"), 400

    try:
        # White (P1) is always "me"; only whos_turn determines who is on roll.
        i_am_on_roll = form.get("whos_turn") == "me"
        player_is_p1 = i_am_on_roll  # P1 on roll when me; P2 on roll when opp

        board = claude_result_to_board(result, player_is_p1=player_is_p1)

        cube_owner_raw = form.get("cube_owner", "center")
        if cube_owner_raw == "center":
            cube_owner = 0
        elif cube_owner_raw == "me":
            cube_owner = 1 if i_am_on_roll else -1
        else:
            cube_owner = -1 if i_am_on_roll else 1

        dice_input = str(form.get("dice", "")).strip()
        dice = dice_input if (dice_input.isdigit() and len(dice_input) == 2) else "00"

        my_score = _safe_int(form.get("my_score"), 0)
        opp_score = _safe_int(form.get("opp_score"), 0)
        p1_score, p2_score = (my_score, opp_score) if i_am_on_roll else (opp_score, my_score)

        # A centred cube is always value 1 (undoubled), regardless of the face shown.
        cube_value = _safe_int(form.get("cube_value"), 1) or 1
        if cube_owner == 0:
            cube_value = 1

        match = {
            "cube_value": cube_value,
            "cube_owner": cube_owner,
            "turn": 1,
            "dice": dice,
            "p1_score": max(0, p1_score),
            "p2_score": max(0, p2_score),
            "is_crawford": bool(form.get("is_crawford", False)),
            "is_jacoby":   bool(form.get("is_jacoby", False)),
            "match_length": max(0, _safe_int(form.get("match_length"), 0)),
        }

        xgid = generate_xgid(board, match)
        gnubg_id = generate_gnubg_id(board, match)
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        log.warning("generate-ids bad input: %s", exc)
        return jsonify(error="Could not build IDs from the given position"), 400

    log.info("Generated XGID: %s", xgid)
    response = {"xgid": xgid, "gnubg_id": gnubg_id}

    analysis_cfg = app_cfg.get("analysis", {})
    if data.get("analysis_enabled"):
        plies = _safe_int(data.get("analysis_plies"), analysis_cfg.get("plies", 4))
        plies = min(max(plies, 0), 4)
        engine, err = _get_gnubg(analysis_cfg)
        if err:
            response["gnubg_error"] = "Move analysis is temporarily unavailable."
        elif engine:
            if not _gnubg_sem.acquire(timeout=GNUBG_WAIT_TIMEOUT):
                response["gnubg_error"] = "Analyzer is busy — please try again."
            else:
                try:
                    log.info("Running gnubg analysis (plies=%d)", plies)
                    analysis = engine.analyze(gnubg_id, plies=plies)
                    log.info("gnubg returned %d moves", len(analysis.moves))
                    response["moves"] = [
                        {"rank": m.rank, "notation": m.notation,
                         "equity": m.equity, "probabilities": m.probabilities}
                        for m in analysis.moves[:5]
                    ]
                    response["cube_action"] = analysis.cube_action
                    response["cube_equities"] = [
                        {"rank": e.rank, "action": e.action, "equity": e.equity}
                        for e in analysis.cube_equities
                    ]
                    if analysis.cubeless_equity is not None:
                        response["cubeless_equity"] = analysis.cubeless_equity
                        response["cubeless_plies"] = analysis.cubeless_plies
                        response["win_probs"] = analysis.win_probs
                except Exception as exc:
                    log.error("gnubg error: %s", exc)
                    response["gnubg_error"] = "Move analysis failed for this position."
                finally:
                    _gnubg_sem.release()

    return jsonify(response)


@app.route("/saved")
@app.route("/history")
def history():
    jobs = []
    try:
        entries = list(DATA_DIR.iterdir())
    except OSError:
        entries = []
    for d in entries:
        meta_path = d / "meta.json"
        if not meta_path.exists():
            continue
        try:
            meta = json.loads(meta_path.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        if meta.get("status") == "done":
            jobs.append(meta)
    # Newest first. created_at is an ISO-8601 UTC string, so it sorts chronologically.
    jobs.sort(key=lambda m: m.get("created_at") or "", reverse=True)
    jobs = jobs[:50]
    analysis_cfg = app_cfg.get("analysis", {})
    return render_template("saved.html", jobs=jobs,
        analysis_enabled=analysis_cfg.get("enabled", False),
        analysis_plies=int(analysis_cfg.get("plies", 4)),
    )


# ── Error handlers (never leak stack traces) ────────────────────────────────────

@app.errorhandler(404)
def _404(e):
    if request.path.startswith(("/job", "/analyze", "/generate")):
        return jsonify(error="Not found"), 404
    return e, 404


@app.errorhandler(413)
def _413(e):
    return jsonify(error=f"Image too large (max {MAX_UPLOAD_MB} MB)"), 413


@app.errorhandler(429)
def _429(e):
    return jsonify(error="Too many requests — please slow down."), 429


@app.errorhandler(500)
def _500(e):
    return jsonify(error="Something went wrong. Please try again."), 500


@app.errorhandler(Exception)
def _unhandled(e):
    # Werkzeug HTTP exceptions carry their own status; pass them through.
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    log.exception("Unhandled exception on %s", request.path)
    return jsonify(error="Something went wrong. Please try again."), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    try:
        from waitress import serve
        log.info("Starting (waitress) on port %d", port)
        serve(app, host="0.0.0.0", port=port, threads=int(os.environ.get("THREADS", 8)))
    except ImportError:
        log.warning("waitress not installed — falling back to Flask dev server (not for production)")
        app.run(host="0.0.0.0", port=port, threaded=True)
