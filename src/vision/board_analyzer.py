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
3. "Borne off" means the checker has left the board completely (late game only). If all 15 checkers are visible on the board, none are borne off.

AUTHORITATIVE ORIENTATION — the user physically examined this board and confirmed it.
Use EXACTLY this point numbering. If your visual reading seems to contradict it, you
mis-identified a point — recount within this numbering, do NOT renumber the board.
The board has four quadrants around a central vertical BAR:
{quadrant_layout}
Within each group the points are numbered consecutively (1,2,3,… toward the bar for 1–6;
the same consecutive pattern for each group). Player 2 moves opposite to Player 1.
{extra_hints}
COUNTING PROTOCOL:
Step 0. BEFORE counting checkers, scan the board for the two dice and the doubling cube
  (details below). Note them now so you don't forget them after the counting work.
Step 1. For each of the 24 points, identify the color (or empty) then count the stack disc by disc.
  Tall stacks (5, 6, 8+ checkers) are common — count every layer.
Step 2. Count bar checkers for each color.
Step 3. Tally: p1_visible = all p1 point counts + p1 bar. Must be ≤ 15. Same for p2.
  If either exceeds 15, recount before writing your answer.

READ FROM THE PHOTO:
Dice: look for two six-sided dice with pips. Report as a 2-digit string, higher die first (e.g. "53").
  Use "" if the dice have not been rolled yet or are not visible.
Doubling cube: a separate larger cube with faces 2, 4, 8, 16, 32, 64 (there is NO "1" face).
  It is NOT a game die. Determine its POSITION first:
  - If it sits in the CENTRE (on the bar rail, between the players) or is absent, the game is
    undoubled: report cube = 1 and cube_owner = "center". Do this even if a face like 64 shows up —
    a centred cube always means value 1; the visible face is irrelevant.
  - Only if the cube is clearly on ONE player's side does the face value count: report cube = that
    face number (2/4/8/16/32/64) and cube_owner = "p1" or "p2" for whichever side it's on.

Think briefly if you must, then return your answer as a single JSON object in a ```json
code block. Use this exact shape:
{{
  "player1_color": "short color description, e.g. dark brown",
  "player2_color": "short color description, e.g. white",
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
}}"""

_RECHECK_PROMPT_BASE = """You analyzed this backgammon board but the result has the following errors:

{errors}

Look at the board again. Pay close attention to the specific points or counts mentioned above.
Reminders:
- Each player must have ≤ 15 visible checkers (points + bar).
- One color per point — never both.
- Count tall stacks disc by disc.
- The orientation was given to you authoritatively — do not change it.

Return a fully corrected JSON object in exactly the same format, in a ```json code block."""

HOME_CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")


def _quadrant_layout(home_corner: str) -> str:
    """Describe which photo quadrant holds each point group, derived from the home corner.

    Backgammon geometry: points 1–6 (home) and 7–12 (outer) share the home player's
    row, split by the bar; 13–18 sits above 7–12 and 19–24 sits above 1–6 (point 24
    is directly across from point 1). Everything follows from which corner is home.
    """
    if home_corner not in HOME_CORNERS:
        home_corner = "bottom-right"
    vert, horiz = home_corner.split("-")          # e.g. "bottom", "left"
    other_vert = "top" if vert == "bottom" else "bottom"
    other_horiz = "right" if horiz == "left" else "left"
    groups = [
        ("Points  1–6  (Player 1's HOME board)", vert, horiz),
        ("Points  7–12 (Player 1's outer board)", vert, other_horiz),
        ("Points 13–18", other_vert, other_horiz),
        ("Points 19–24", other_vert, horiz),
    ]
    return "\n".join(
        f"- {label}: the {v}-{h} quadrant of the photo." for label, v, h in groups
    )


def build_prompt(home_corner: str = "bottom-right", extra_hints: str = "") -> str:
    hint_line = f"Additional context: {extra_hints}\n" if extra_hints.strip() else ""
    return _BOARD_PROMPT_BASE.format(
        quadrant_layout=_quadrant_layout(home_corner),
        extra_hints=hint_line,
    )


def build_recheck_prompt(errors: list[str]) -> str:
    return _RECHECK_PROMPT_BASE.format(errors="\n".join(f"- {e}" for e in errors))


def normalize_off(result: dict) -> dict:
    """Set off = 15 - (board + bar) for each player.

    Borne-off checkers may be out of frame, so we compute rather than trust the model.
    """
    board = result.get("board", {})
    bar = result.get("bar", [0, 0])
    visible1 = sum(int(v[0]) for v in board.values()) + int(bar[0])
    visible2 = sum(int(v[1]) for v in board.values()) + int(bar[1])
    result = dict(result)
    result["off"] = [max(0, 15 - visible1), max(0, 15 - visible2)]
    return result


def validate_result(result: dict) -> list[str]:
    """Return error strings for things actually checkable from a photo.

    Checks: no point has both colors; neither player has >15 visible checkers.
    Does NOT check total=15 (borne-off checkers may be out of frame).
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


def _extract_json(text: str) -> dict:
    """Pull the JSON object out of a model response, however it's wrapped.

    Models love to narrate before answering and wrap the result in ```json fences.
    We must NEVER discard a parseable answer just because it has prose around it —
    that wastes a paid API call. Strategy, in order:
      1. Whole string parses as JSON.
      2. The content of a ```json (or ```) fence parses.
      3. The first balanced {...} object (brace-scanned, string-aware) parses.
    """
    text = text.strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Any fenced code block — grab the largest one and try it.
    for m in sorted(re.finditer(r"```(?:json)?\s*(.*?)```", text, re.DOTALL),
                    key=lambda m: len(m.group(1)), reverse=True):
        try:
            return json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue

    # Brace-scan: find the first balanced object, ignoring braces inside strings.
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            c = text[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start:i + 1]
                    try:
                        return json.loads(candidate)
                    except json.JSONDecodeError:
                        break  # not valid; advance to next '{'
        start = text.find("{", start + 1)

    raise ValueError(f"No parseable JSON object in response:\n{text[:800]}")


def analyze_board_once(image_bytes: bytes, provider: BoardAnalyzerProvider, prompt: str) -> dict:
    """Single attempt — raises on any failure. Retry logic is the caller's job."""
    raw = provider.analyze(image_bytes, prompt)
    result = _extract_json(raw)
    if not isinstance(result, dict) or "board" not in result:
        raise ValueError(f"Parsed JSON is not a board result:\n{str(result)[:400]}")
    return result


def analyze_board_with_recheck(
    image_bytes: bytes,
    provider: BoardAnalyzerProvider,
    prompt: str,
    max_rechecks: int = 2,
) -> tuple[dict, list[str]]:
    """Analyze board, re-reading with targeted feedback if validation fails.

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
