"""Snapgammon — Flask frontend."""

import logging
import os

from flask import Flask, render_template, request, jsonify

import config as cfg
from vision.board_detector import load_image, detect_and_warp, bgr_to_jpeg_bytes, CV2_AVAILABLE
from vision.board_analyzer import analyze_board, claude_result_to_board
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

# gnubg engine — one instance per process
_gnubg = None
_gnubg_error = None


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
    """Return (provider_name, api_key, model, error_or_None)."""
    provider_name = app_cfg.get("provider", "gemini")
    provider_cfg = app_cfg.get(provider_name, {})
    api_key = provider_cfg.get("api_key") or os.environ.get(
        "ANTHROPIC_API_KEY" if provider_name == "anthropic" else "GEMINI_API_KEY", ""
    )
    model = provider_cfg.get("model") or cfg.PROVIDER_MODELS.get(provider_name, [""])[0]
    if not api_key:
        return provider_name, "", model, f"No API key configured for {provider_name}. Edit config.json."
    return provider_name, api_key, model, None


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

    preprocess  = request.form.get("preprocess", "true") == "true"
    home_corner = request.form.get("home_corner", "bottom-right")
    extra_hints = request.form.get("extra_hints", "").strip()

    f = request.files.get("image")
    if not f:
        return jsonify(error="No image uploaded"), 400

    raw_bytes = f.read()
    log.info("Image received: %d bytes, provider=%s model=%s corner=%s",
             len(raw_bytes), provider_name, model, home_corner)

    img = load_image(raw_bytes)

    if preprocess:
        warped, warp_ok = detect_and_warp(img)
        send_bytes = bgr_to_jpeg_bytes(warped)
        warp_msg = "Board detected and straightened" if warp_ok else "Board outline not found — sent full image"
        log.info("Warp: %s", warp_msg)
    else:
        send_bytes = raw_bytes
        warp_msg = ""

    try:
        provider = cfg.make_provider(provider_name, api_key, model)
        result = analyze_board(send_bytes, provider,
                               home_corner=home_corner, extra_hints=extra_hints)
        log.info("Board analysis complete — confidence=%s", result.get("confidence"))
    except Exception as exc:
        log.error("Vision analysis failed: %s", exc)
        return jsonify(error=f"Vision analysis failed: {exc}"), 500

    return jsonify(result=result, warp_msg=warp_msg)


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
                log.error("gnubg analysis error: %s", exc)
                response["gnubg_error"] = str(exc)

    return jsonify(response)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    log.info("Starting on port %d", port)
    app.run(host="0.0.0.0", port=port)
