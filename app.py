"""Snapgammon — snap a backgammon board, get an XGID string."""

import io
import os

import streamlit as st
from PIL import Image

import config as cfg
from vision.board_detector import load_image, detect_and_warp, bgr_to_jpeg_bytes, bgr_to_pil
from vision.board_analyzer import analyze_board, claude_result_to_board
from xgid import generate_xgid
from gnubg_id import generate_gnubg_id

# ── Page config ───────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="Snapgammon",
    page_icon="🎲",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# ── Load config ───────────────────────────────────────────────────────────────

app_cfg = cfg.load()

# ── Sidebar ───────────────────────────────────────────────────────────────────

with st.sidebar:
    st.header("Provider")

    provider_name = st.selectbox(
        "Vision provider",
        list(cfg.PROVIDER_MODELS.keys()),
        index=list(cfg.PROVIDER_MODELS.keys()).index(app_cfg.get("provider", "gemini")),
        format_func=str.capitalize,
    )

    provider_cfg = app_cfg.get(provider_name, {})
    env_key = os.environ.get(
        "ANTHROPIC_API_KEY" if provider_name == "anthropic" else "GEMINI_API_KEY", ""
    )
    api_key = st.text_input(
        "API key",
        type="password",
        value=provider_cfg.get("api_key") or env_key,
        help="Gemini: aistudio.google.com  |  Anthropic: console.anthropic.com",
    )

    default_model = provider_cfg.get("model") or cfg.PROVIDER_MODELS[provider_name][0]
    model_options = cfg.PROVIDER_MODELS[provider_name]
    if default_model not in model_options:
        model_options = [default_model] + model_options
    model = st.selectbox("Model", model_options)

    st.divider()
    preprocess = st.toggle("Auto-warp board", value=True)

    st.divider()
    analysis_cfg = app_cfg.get("analysis", {})
    analysis_enabled = st.toggle(
        "gnubg analysis",
        value=analysis_cfg.get("enabled", False),
        help="Requires gnubg installed on the server.",
    )
    analysis_plies = st.slider("Analysis depth (plies)", 0, 3, int(analysis_cfg.get("plies", 2)))

# ── gnubg engine (one per server process, kept alive in session state) ────────

if analysis_enabled:
    if "gnubg" not in st.session_state:
        try:
            from analysis.gnubg_engine import GnubgEngine
            gnubg_path = analysis_cfg.get("gnubg_path", "gnubg")
            st.session_state.gnubg = GnubgEngine(gnubg_path=gnubg_path, default_plies=analysis_plies)
        except Exception as exc:
            st.session_state.gnubg = None
            st.session_state.gnubg_error = str(exc)

# ── Header ────────────────────────────────────────────────────────────────────

st.title("🎲 Snapgammon")
st.caption("Snap a backgammon board → instant XGID for eXtreme Gammon")

# ── Image input ───────────────────────────────────────────────────────────────

tab_cam, tab_upload = st.tabs(["📷 Camera", "📁 Upload"])
with tab_cam:
    cam_img = st.camera_input("Point at the board and tap")
with tab_upload:
    up_img = st.file_uploader("Upload a photo", type=["jpg", "jpeg", "png", "webp"])

image_file = cam_img or up_img

if not image_file:
    st.stop()

if not api_key:
    st.warning(
        "Add an API key in the sidebar.  \n"
        "**Gemini** (recommended): free tier at aistudio.google.com  \n"
        "**Anthropic**: pay-per-use at console.anthropic.com"
    )
    st.stop()

# ── Preprocess ────────────────────────────────────────────────────────────────

raw_bytes = image_file.read()

with st.spinner("Preparing image…"):
    bgr = load_image(raw_bytes)
    if preprocess:
        warped, warp_ok = detect_and_warp(bgr)
        send_bytes = bgr_to_jpeg_bytes(warped)
        preview_img = bgr_to_pil(warped)
        if warp_ok:
            st.success("Board detected and straightened ✓", icon="✅")
        else:
            st.info("Board outline not found — sending full image.", icon="ℹ️")
    else:
        send_bytes = raw_bytes
        preview_img = Image.open(io.BytesIO(raw_bytes))

with st.expander("Preview", expanded=False):
    st.image(preview_img, use_container_width=True)

# ── Board analysis (vision model) ─────────────────────────────────────────────

if "board_result" not in st.session_state:
    st.session_state.board_result = None

if st.button(
    f"🔍 Analyze Board  ({provider_name.capitalize()} / {model})",
    type="primary",
    use_container_width=True,
):
    with st.spinner(f"Asking {provider_name.capitalize()} to read the board…"):
        try:
            provider = cfg.make_provider(provider_name, api_key, model)
            st.session_state.board_result = analyze_board(send_bytes, provider)
        except Exception as exc:
            st.error(f"Vision analysis failed: {exc}")
            st.stop()

if st.session_state.board_result is None:
    st.stop()

result = st.session_state.board_result

# ── Confidence ────────────────────────────────────────────────────────────────

st.divider()
col_conf, col_note = st.columns([1, 2])
confidence = result.get("confidence", "?")
conf_icon = {"high": "🟢", "medium": "🟡", "low": "🔴"}.get(confidence, "⚪")
col_conf.metric("Confidence", f"{conf_icon} {confidence}")
if result.get("orientation_note"):
    col_note.caption(f"ℹ️ {result['orientation_note']}")

p1_color = result.get("player1_color", "Player 1")
p2_color = result.get("player2_color", "Player 2")

# ── Match details form ────────────────────────────────────────────────────────

st.subheader("Match details")
st.caption("The photo can't show score or cube — fill these in.")

with st.form("match_form"):
    col_a, col_b = st.columns(2)
    with col_a:
        your_color = st.radio("Your checkers", [f"Player 1 ({p1_color})", f"Player 2 ({p2_color})"])
        whos_turn = st.radio("On roll", ["Me", "Opponent"])
    with col_b:
        my_score = st.number_input("My score", min_value=0, max_value=50, value=0, step=1)
        opp_score = st.number_input("Opp score", min_value=0, max_value=50, value=0, step=1)
        match_length = st.number_input("Match length (0 = money)", min_value=0, max_value=99, value=0, step=1)

    col_c, col_d = st.columns(2)
    with col_c:
        cube_value = st.select_slider("Cube", options=[1, 2, 4, 8, 16, 32, 64], value=1)
        cube_owner_label = st.radio("Cube owned by", ["Center", "Me", "Opponent"])
    with col_d:
        dice_input = st.text_input("Dice rolled (e.g. 31)", value="", max_chars=2, placeholder="31")
        is_crawford = st.checkbox("Crawford game")

    submitted = st.form_submit_button("Generate XGID", type="primary", use_container_width=True)

if not submitted:
    st.stop()

# ── Build position ────────────────────────────────────────────────────────────

i_am_p1 = your_color.startswith("Player 1")
i_am_on_roll = whos_turn == "Me"
player_is_p1 = i_am_p1 if i_am_on_roll else not i_am_p1

board = claude_result_to_board(result, player_is_p1=player_is_p1)

cube_owner_map = {"Center": 0, "Me": 1 if i_am_on_roll else -1, "Opponent": -1 if i_am_on_roll else 1}
dice = dice_input.strip() if (dice_input.strip().isdigit() and len(dice_input.strip()) == 2) else "00"
p1_score, p2_score = (my_score, opp_score) if i_am_on_roll else (opp_score, my_score)

match = {
    "cube_value": cube_value,
    "cube_owner": cube_owner_map[cube_owner_label],
    "turn": 1,
    "dice": dice,
    "p1_score": p1_score,
    "p2_score": p2_score,
    "is_crawford": is_crawford,
    "match_length": match_length,
}

xgid  = generate_xgid(board, match)
gnubg_id = generate_gnubg_id(board, match)

# ── IDs ───────────────────────────────────────────────────────────────────────

st.divider()
col_xg, col_gnu = st.columns(2)
with col_xg:
    st.subheader("eXtreme Gammon")
    st.code(xgid, language=None)
    st.caption("Ctrl+V in XG, or File → Import → Position from Clipboard.")
with col_gnu:
    st.subheader("GNU Backgammon")
    st.code(gnubg_id, language=None)

# ── gnubg move analysis ───────────────────────────────────────────────────────

if analysis_enabled:
    st.divider()
    st.subheader("Best moves")

    engine = st.session_state.get("gnubg")
    if engine is None:
        st.error(f"gnubg failed to start: {st.session_state.get('gnubg_error', 'unknown error')}")
    elif dice == "00":
        st.info("Enter the dice roll above to get move suggestions.", icon="🎲")
    else:
        with st.spinner("Asking gnubg…"):
            try:
                analysis = engine.analyze(gnubg_id, plies=analysis_plies)
            except Exception as exc:
                st.error(f"gnubg error: {exc}")
                analysis = None

        if analysis:
            if analysis.cube_action:
                st.info(f"Cube: **{analysis.cube_action}**", icon="🎲")
            if analysis.moves:
                for m in analysis.moves[:5]:
                    cols = st.columns([1, 5, 2])
                    cols[0].markdown("🥇" if m.rank == 1 else f"{m.rank}.")
                    cols[1].markdown(f"**{m.notation}**")
                    cols[2].markdown(f"`{m.equity:+.3f}`")
            else:
                st.warning("gnubg returned no moves — check the dice are set correctly.")

# ── Detected position ─────────────────────────────────────────────────────────

st.subheader("Detected position")
occupied = {pt: c for pt, c in result["board"].items() if c[0] > 0 or c[1] > 0}
if occupied:
    rows = []
    for pt in sorted(occupied, key=lambda x: int(x)):
        p1, p2 = occupied[pt]
        rows.append({"Point": pt, p1_color: p1 or "", p2_color: p2 or ""})
    p1b, p2b = result["bar"]
    if p1b or p2b:
        rows.append({"Point": "Bar", p1_color: p1b or "", p2_color: p2b or ""})
    p1o, p2o = result.get("off", [0, 0])
    if p1o or p2o:
        rows.append({"Point": "Off", p1_color: p1o or "", p2_color: p2o or ""})
    st.dataframe(rows, hide_index=True, use_container_width=True)
