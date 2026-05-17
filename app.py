"""Snapgammon — snap a backgammon board, get an XGID string."""

import os
import io

import streamlit as st
from PIL import Image

from vision.board_detector import load_image, detect_and_warp, bgr_to_jpeg_bytes, bgr_to_pil
from vision.claude_analyzer import analyze_board, claude_result_to_board
from xgid import generate_xgid, flip_board

# ── Page config ──────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="Snapgammon",
    page_icon="🎲",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# ── Sidebar: settings ─────────────────────────────────────────────────────────

with st.sidebar:
    st.header("Settings")
    api_key = st.text_input(
        "Anthropic API key",
        type="password",
        value=os.environ.get("ANTHROPIC_API_KEY", ""),
        help="Get one at console.anthropic.com",
    )
    model = st.selectbox(
        "Model",
        ["claude-opus-4-7", "claude-sonnet-4-6"],
        index=0,
        help="Opus is more accurate; Sonnet is faster and cheaper.",
    )
    preprocess = st.toggle(
        "Auto-warp board",
        value=True,
        help="Use OpenCV to detect and straighten the board before sending to Claude.",
    )

# ── Header ────────────────────────────────────────────────────────────────────

st.title("🎲 Snapgammon")
st.caption("Snap a backgammon board → instant XGID for eXtreme Gammon analysis")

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
    st.warning("Enter your Anthropic API key in the sidebar to continue.")
    st.stop()

# ── Process image ─────────────────────────────────────────────────────────────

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

with st.expander("Preview (image sent to Claude)", expanded=False):
    st.image(preview_img, use_container_width=True)

# ── Analyze ───────────────────────────────────────────────────────────────────

if "analysis" not in st.session_state:
    st.session_state.analysis = None
    st.session_state.send_bytes = None

if st.button("🔍 Analyze Board", type="primary", use_container_width=True):
    with st.spinner("Claude is reading the board…"):
        try:
            result = analyze_board(send_bytes, api_key=api_key, model=model)
            st.session_state.analysis = result
            st.session_state.send_bytes = send_bytes
        except Exception as exc:
            st.error(f"Analysis failed: {exc}")
            st.stop()

if st.session_state.analysis is None:
    st.stop()

result = st.session_state.analysis

# ── Show detected colors & confidence ─────────────────────────────────────────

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
st.caption("The board photo can't show score or cube — fill these in.")

with st.form("match_form"):
    col_a, col_b = st.columns(2)

    with col_a:
        your_color = st.radio(
            "Your checkers",
            [f"Player 1 ({p1_color})", f"Player 2 ({p2_color})"],
            help="Which color are your pieces?",
        )
        whos_turn = st.radio(
            "On roll",
            ["Me", "Opponent"],
        )

    with col_b:
        my_score = st.number_input("My score", min_value=0, max_value=50, value=0, step=1)
        opp_score = st.number_input("Opp score", min_value=0, max_value=50, value=0, step=1)
        match_length = st.number_input("Match length (0 = money)", min_value=0, max_value=99, value=0, step=1)

    col_c, col_d = st.columns(2)
    with col_c:
        cube_value = st.select_slider("Cube", options=[1, 2, 4, 8, 16, 32, 64], value=1)
        cube_owner_label = st.radio("Cube owned by", ["Center", "Me", "Opponent"])
    with col_d:
        dice_input = st.text_input(
            "Dice rolled (e.g. 31, or leave blank)",
            value="",
            max_chars=2,
            placeholder="31",
        )
        is_crawford = st.checkbox("Crawford game")

    submitted = st.form_submit_button("Generate XGID", type="primary", use_container_width=True)

if not submitted:
    st.stop()

# ── Build board state ─────────────────────────────────────────────────────────

i_am_p1 = your_color.startswith("Player 1")
i_am_on_roll = whos_turn == "Me"

# "player" in the board state = whoever is on roll
if i_am_p1:
    player_is_p1 = i_am_on_roll   # if I'm p1 and on roll → player=p1; else player=p2
else:
    player_is_p1 = not i_am_on_roll

board = claude_result_to_board(result, player_is_p1=player_is_p1)

# ── Build match state ─────────────────────────────────────────────────────────

cube_owner_map = {"Center": 0, "Me": 1 if i_am_on_roll else -1, "Opponent": -1 if i_am_on_roll else 1}
cube_owner = cube_owner_map[cube_owner_label]

dice = dice_input.strip() if dice_input.strip().isdigit() and len(dice_input.strip()) == 2 else "00"

# Scores from the on-roll player's perspective
if i_am_on_roll:
    p1_score, p2_score = my_score, opp_score
else:
    p1_score, p2_score = opp_score, my_score

match = {
    "cube_value": cube_value,
    "cube_owner": cube_owner,
    "turn": 1,   # always 1 — XGID convention is player-on-roll perspective
    "dice": dice,
    "p1_score": p1_score,
    "p2_score": p2_score,
    "is_crawford": is_crawford,
    "match_length": match_length,
}

xgid = generate_xgid(board, match)

# ── Output ────────────────────────────────────────────────────────────────────

st.divider()
st.subheader("Your XGID")
st.code(xgid, language=None)
st.caption("In eXtreme Gammon: copy the string above, then press Ctrl+V (or File → Import → Position from Clipboard).")

# Board summary table
st.subheader("Detected position")
occupied = {
    pt: counts
    for pt, counts in result["board"].items()
    if counts[0] > 0 or counts[1] > 0
}
if occupied:
    rows = []
    for pt in sorted(occupied, key=lambda x: int(x)):
        p1, p2 = occupied[pt]
        rows.append(
            {
                "Point": pt,
                p1_color: p1 if p1 else "",
                p2_color: p2 if p2 else "",
            }
        )
    bar_p1, bar_p2 = result["bar"]
    if bar_p1 or bar_p2:
        rows.append({"Point": "Bar", p1_color: bar_p1 or "", p2_color: bar_p2 or ""})
    off_p1, off_p2 = result.get("off", [0, 0])
    if off_p1 or off_p2:
        rows.append({"Point": "Off", p1_color: off_p1 or "", p2_color: off_p2 or ""})
    st.dataframe(rows, hide_index=True, use_container_width=True)
