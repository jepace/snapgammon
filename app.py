"""Snapgammon — snap a backgammon board, get an XGID string."""

import io
import os

import requests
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

# ── Sidebar: provider settings ────────────────────────────────────────────────

with st.sidebar:
    st.header("Provider")

    provider_name = st.selectbox(
        "Vision provider",
        list(cfg.PROVIDER_MODELS.keys()),
        index=list(cfg.PROVIDER_MODELS.keys()).index(app_cfg.get("provider", "gemini")),
        format_func=str.capitalize,
    )

    provider_cfg = app_cfg.get(provider_name, {})

    # API key: config.json → env var → manual entry
    env_key = os.environ.get(
        "ANTHROPIC_API_KEY" if provider_name == "anthropic" else "GEMINI_API_KEY", ""
    )
    api_key = st.text_input(
        "API key",
        type="password",
        value=provider_cfg.get("api_key") or env_key,
        help=(
            "Get a free Gemini key at aistudio.google.com  |  "
            "Anthropic API (paid) at console.anthropic.com"
        ),
    )

    default_model = provider_cfg.get("model") or cfg.PROVIDER_MODELS[provider_name][0]
    model_options = cfg.PROVIDER_MODELS[provider_name]
    if default_model not in model_options:
        model_options = [default_model] + model_options
    model = st.selectbox("Model", model_options)

    st.divider()
    preprocess = st.toggle(
        "Auto-warp board",
        value=True,
        help="OpenCV perspective correction before sending to the vision model.",
    )

    st.divider()
    st.subheader("Analysis engine")
    analysis_cfg = app_cfg.get("analysis", {})
    analysis_enabled = st.toggle(
        "Enable gnubg analysis",
        value=analysis_cfg.get("enabled", False),
        help="Requires the analysis server to be running (python analysis/server.py).",
    )
    analysis_url = st.text_input(
        "Server URL",
        value=analysis_cfg.get("server_url", "http://127.0.0.1:8502"),
    )
    analysis_plies = st.slider("Analysis depth (plies)", 0, 3, int(analysis_cfg.get("plies", 2)))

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
        "**Gemini** (recommended): free tier available at aistudio.google.com  \n"
        "**Anthropic**: pay-per-use at console.anthropic.com (not included with Claude Pro)"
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

with st.expander("Preview (image sent to model)", expanded=False):
    st.image(preview_img, use_container_width=True)

# ── Analyze ───────────────────────────────────────────────────────────────────

if "analysis" not in st.session_state:
    st.session_state.analysis = None

if st.button(
    f"🔍 Analyze Board  ({provider_name.capitalize()} / {model})",
    type="primary",
    use_container_width=True,
):
    with st.spinner(f"Asking {provider_name.capitalize()} to read the board…"):
        try:
            provider = cfg.make_provider(provider_name, api_key, model)
            result = analyze_board(send_bytes, provider)
            st.session_state.analysis = result
        except Exception as exc:
            st.error(f"Analysis failed: {exc}")
            st.stop()

if st.session_state.analysis is None:
    st.stop()

result = st.session_state.analysis

# ── Confidence & colors ───────────────────────────────────────────────────────

st.divider()
col_conf, col_note = st.columns([1, 2])
confidence = result.get("confidence", "?")
conf_icon = {"high": "🟢", "medium": "🟡", "low": "🔴"}.get(confidence, "⚪")
col_conf.metric("Confidence", f"{conf_icon} {confidence}")
if result.get("orientation_note"):
    col_note.caption(f"ℹ️ {result['orientation_note']}")

p1_color = result.get("player1_color", "Player 1")
p2_color = result.get("player2_color", "Player 2")

# ── Match-state form ──────────────────────────────────────────────────────────

st.subheader("Match details")
st.caption("The photo can't show score or cube — fill these in.")

with st.form("match_form"):
    col_a, col_b = st.columns(2)

    with col_a:
        your_color = st.radio(
            "Your checkers",
            [f"Player 1 ({p1_color})", f"Player 2 ({p2_color})"],
        )
        whos_turn = st.radio("On roll", ["Me", "Opponent"])

    with col_b:
        my_score = st.number_input("My score", min_value=0, max_value=50, value=0, step=1)
        opp_score = st.number_input("Opp score", min_value=0, max_value=50, value=0, step=1)
        match_length = st.number_input(
            "Match length (0 = money)", min_value=0, max_value=99, value=0, step=1
        )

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

# ── Build board + match state ─────────────────────────────────────────────────

i_am_p1 = your_color.startswith("Player 1")
i_am_on_roll = whos_turn == "Me"
player_is_p1 = i_am_p1 if i_am_on_roll else not i_am_p1

board = claude_result_to_board(result, player_is_p1=player_is_p1)

cube_owner_map = {
    "Center": 0,
    "Me": 1 if i_am_on_roll else -1,
    "Opponent": -1 if i_am_on_roll else 1,
}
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

xgid = generate_xgid(board, match)
gnubg = generate_gnubg_id(board, match)

# ── Output ────────────────────────────────────────────────────────────────────

st.divider()

col_xg, col_gnu = st.columns(2)

with col_xg:
    st.subheader("eXtreme Gammon")
    st.code(xgid, language=None)
    st.caption("Ctrl+V in XG, or File → Import → Position from Clipboard.")

with col_gnu:
    st.subheader("GNU Backgammon")
    st.code(gnubg, language=None)
    st.caption("File → Open → Position ID/Match ID, or paste in the ID field.")

# ── gnubg move analysis ───────────────────────────────────────────────────────

if analysis_enabled:
    st.divider()
    st.subheader("Best moves")

    if dice == "00":
        st.info("Enter the dice roll above to get move suggestions.", icon="🎲")
    else:
        with st.spinner("Asking gnubg…"):
            try:
                resp = requests.post(
                    f"{analysis_url.rstrip('/')}/analyze",
                    json={"gnubg_id": gnubg, "plies": analysis_plies},
                    timeout=120,
                )
                resp.raise_for_status()
                data = resp.json()
            except requests.exceptions.ConnectionError:
                st.error(
                    "Cannot reach the analysis server.  "
                    "Start it with:  `python analysis/server.py`"
                )
                data = None
            except Exception as exc:
                st.error(f"Analysis error: {exc}")
                data = None

        if data:
            if data.get("cube_action"):
                st.info(f"Cube: **{data['cube_action']}**", icon="🎲")

            moves = data.get("moves", [])
            if moves:
                for m in moves[:5]:
                    equity_str = f"{m['equity']:+.3f}"
                    badge = "🥇" if m["rank"] == 1 else f"{m['rank']}."
                    cols = st.columns([1, 5, 2])
                    cols[0].markdown(badge)
                    cols[1].markdown(f"**{m['notation']}**")
                    cols[2].markdown(f"`{equity_str}`")
            else:
                st.warning("gnubg returned no moves — check that dice are set correctly.")

            with st.expander("Raw gnubg output", expanded=False):
                # Fetch again just for display — or cache it
                pass

# ── Detected position summary ─────────────────────────────────────────────────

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
