"""Provider-agnostic board analysis: shared prompt, JSON parsing, validation, board conversion."""

import json
import logging
import re

from .providers.base import BoardAnalyzerProvider

log = logging.getLogger(__name__)

_BOARD_PROMPT_BASE = """You are reading a backgammon board photograph. Count every checker with perfect accuracy and return JSON.

STRUCTURAL LAWS — never violate these:
1. Each player has EXACTLY 15 checkers total (on points + bar + borne off).
2. A point holds only ONE color. If you think you see both colors on a point, recount — one is a mis-read.
3. "Borne off" means the checker has left the board completely (end of game only). If you can see all 15 checkers somewhere on the board, off = 0.

BOARD ORIENTATION:
- The board has two rows of 12 triangular points with a vertical BAR in the centre.
- Player 1's home board (points 1–6) is in the {home_corner} corner of the photo.
- BOTTOM ROW: points  1– 6 on the RIGHT of the bar,  points  7–12 on the LEFT.
- TOP ROW:    points 13–18 on the LEFT of the bar,   points 19–24 on the RIGHT.
- Player 2 moves in the opposite direction; their home is the diagonally opposite corner.
{extra_hints}
COUNTING PROTOCOL — follow this exactly:
Step 1. For EACH of the 24 points, working left-to-right across the bottom then right-to-left across the top:
  - State the color you see (or "empty").
  - Count the full stack disc by disc from the point tip outward. Tall stacks (5, 6, even 8 checkers) are common.
Step 2. Count bar checkers for each color.
Step 3. Tally: p1_total = all p1 point counts + p1 bar + p1 off. It MUST equal 15.
  If p1_total ≠ 15, identify which point(s) look tallest or most ambiguous and recount them before writing your answer.
  Same for p2.

ALSO READ FROM THE PHOTO if visible:
- dice: the two dice showing — report as a 2-digit string e.g. "31" (higher die first). Empty string "" if not visible or not yet rolled.
- cube: the doubling cube face value (1, 2, 4, 8, 16, 32, or 64). Use 1 if no cube is visible.
- cube_owner: "p1" if player 1 owns the cube, "p2" if player 2 owns it, "center" if centered or absent.

Return ONLY valid JSON — no prose, no markdown fences:
{{
  "player1_color": "short color description, e.g. dark brown",
  "player2_color": "short color description, e.g. white",
  "orientation_note": "brief note about orientation used, or empty string",
  "confidence": "high | medium | low",
  "dice": "",
  "cube": 1,
  "cube_owner": "center",
  "board": {{
    "1":  [p1_count, p2_count],
    "2":  [p1_count, p2_count],
    "3":  [p1_count, p2_count],
    "4":  [p1_count, p2_count],
    "5":  [p1_count, p2_count],
    "6":  [p1_count, p2_count],
    "7":  [p1_count, p2_count],
    "8":  [p1_count, p2_count],
    "9":  [p1_count, p2_count],
    "10": [p1_count, p2_count],
    "11": [p1_count, p2_count],
    "12": [p1_count, p2_count],
    "13": [p1_count, p2_count],
    "14": [p1_count, p2_count],
    "15": [p1_count, p2_count],
    "16": [p1_count, p2_count],
    "17": [p1_count, p2_count],
    "18": [p1_count, p2_count],
    "19": [p1_count, p2_count],
    "20": [p1_count, p2_count],
    "21": [p1_count, p2_count],
    "22": [p1_count, p2_count],
    "23": [p1_count, p2_count],
    "24": [p1_count, p2_count]
  }},
  "bar": [p1_bar_count, p2_bar_count]
}}
Do NOT include an "off" field — borne-off counts are computed separately."""

_RECHECK_PROMPT_BASE = """You analyzed this backgammon board but the result has the following errors:

{errors}

Look at the board again. Pay close attention to the specific points or counts mentioned above.
Reminders:
- Each player must have EXACTLY 15 checkers (points + bar + off).
- One color per point — never both.
- Count tall stacks disc by disc.
- Dice, cube, and cube_owner: re-read from the photo; don't change if they were already correct.

Return a fully corrected JSON object in exactly the same format — no prose, no fences."""

HOME_CORNERS = {
    "bottom-right": "bottom-right",
    "bottom-left":  "bottom-left",
    "top-right":    "top-right",
    "top-left":     "top-left",
}


def build_prompt(home_corner: str = "bottom-right", extra_hints: str = "") -> str:
    hint_line = f"Additional context: {extra_hints}\n" if extra_hints.strip() else ""
    return _BOARD_PROMPT_BASE.format(
        home_corner=HOME_CORNERS.get(home_corner, "bottom-right"),
        extra_hints=hint_line,
    )


def build_recheck_prompt(errors: list[str]) -> str:
    return _RECHECK_PROMPT_BASE.format(errors="\n".join(f"- {e}" for e in errors))


def normalize_off(result: dict) -> dict:
    """Set off counts to 15 - (board + bar) for each player.

    The model cannot see borne-off checkers that are out of frame, so we
    compute off as whatever is missing rather than trusting the model's guess.
    Clamps to [0, 15] to handle slight overcounts gracefully.
    """
    board = result.get("board", {})
    bar = result.get("bar", [0, 0])
    visible1 = sum(int(v[0]) for v in board.values()) + int(bar[0])
    visible2 = sum(int(v[1]) for v in board.values()) + int(bar[1])
    result = dict(result)
    result["off"] = [max(0, 15 - visible1), max(0, 15 - visible2)]
    return result


def validate_result(result: dict) -> list[str]:
    """Return list of human-readable error strings. Empty list = valid.

    Only checks things that are actually detectable from the photo:
    - No point holds both colors (structurally impossible in backgammon).
    - Neither player has more than 15 visible checkers (overcounting).
    The 15-checker total is NOT checked here — borne-off checkers may be
    out of frame and are computed separately by normalize_off().
    """
    errors = []
    board = result.get("board", {})
    bar = result.get("bar", [0, 0])

    for pt, counts in board.items():
        c1, c2 = int(counts[0]), int(counts[1])
        if c1 > 0 and c2 > 0:
            errors.append(f"Point {pt} has both colors ({c1} P1, {c2} P2) — impossible")

    visible1 = sum(int(v[0]) for v in board.values()) + int(bar[0])
    visible2 = sum(int(v[1]) for v in board.values()) + int(bar[1])
    if visible1 > 15:
        errors.append(f"Player 1 has {visible1} visible checkers (max 15) — recount")
    if visible2 > 15:
        errors.append(f"Player 2 has {visible2} visible checkers (max 15) — recount")

    return errors


def classify_error(exc: Exception) -> tuple[str, float]:
    """Return (label, suggested_delay_seconds) for a provider exception."""
    msg = str(exc).lower()
    typ = type(exc).__name__.lower()
    if "429" in msg or "resource_exhausted" in typ or "ratelimit" in msg or "quota" in msg:
        return "rate-limited", 60
    if "503" in msg or "unavailable" in msg or "overloaded" in msg:
        return "unavailable", 10
    if "timeout" in msg or "deadline" in msg:
        return "timeout", 15
    return "error", 10


def analyze_board_once(image_bytes: bytes, provider: BoardAnalyzerProvider, prompt: str) -> dict:
    """Single attempt — raises on any failure. Retry logic is the caller's job."""
    raw = provider.analyze(image_bytes, prompt)
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Provider returned non-JSON:\n{text}") from exc


def analyze_board_with_recheck(
    image_bytes: bytes,
    provider: BoardAnalyzerProvider,
    prompt: str,
    max_rechecks: int = 2,
) -> tuple[dict, list[str]]:
    """Analyze board, automatically re-reading if validation fails.

    Returns (result, remaining_errors). remaining_errors is empty on clean read.
    """
    result = analyze_board_once(image_bytes, provider, prompt)
    errors = validate_result(result)

    for attempt in range(max_rechecks):
        if not errors:
            break
        log.warning("Validation failed (attempt %d/%d): %s", attempt + 1, max_rechecks, errors)
        recheck_prompt = build_recheck_prompt(errors)
        result = analyze_board_once(image_bytes, provider, recheck_prompt)
        errors = validate_result(result)

    if errors:
        log.warning("Still invalid after %d recheck(s): %s", max_rechecks, errors)
    else:
        log.info("Board validated clean")

    result = normalize_off(result)
    return result, errors


def claude_result_to_board(result: dict, player_is_p1: bool) -> list[int]:
    """Convert provider JSON result to a 26-element board-state list.

    board[0]    = player-on-roll bar
    board[1-24] = points 1-24 from the player-on-roll's OWN perspective
                  (pt1 = their home/ace, pt24 = their starting far point)
    board[25]   = opponent bar (negative)

    Positive values = player-on-roll checkers, negative = opponent.
    """
    board = [0] * 26

    for pt_str, counts in result["board"].items():
        pt = int(pt_str)   # pt is in P1's numbering (from the AI)
        p1, p2 = int(counts[0]), int(counts[1])
        if player_is_p1:
            board[pt] = p1 - p2
        else:
            # P2 is on roll; their pt i = P1's pt (25-i), so mirror the index
            board[25 - pt] = p2 - p1

    p1_bar, p2_bar = int(result["bar"][0]), int(result["bar"][1])
    if player_is_p1:
        board[0] = p1_bar
        board[25] = -p2_bar
    else:
        board[0] = p2_bar
        board[25] = -p1_bar

    return board
