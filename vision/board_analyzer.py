"""Provider-agnostic board analysis: shared prompt, JSON parsing, board conversion."""

import json
import logging
import re
import time

from .providers.base import BoardAnalyzerProvider

log = logging.getLogger(__name__)

_BOARD_PROMPT_BASE = """Carefully analyze this backgammon board image.

BOARD ORIENTATION — how to number the points:
- The board has TWO rows of 12 triangular points and a vertical BAR in the centre.
- Player 1's home board (points 1-6) is in the {home_corner} corner of the photo.
- BOTTOM ROW: points 1-6 on the RIGHT of the bar, points 7-12 on the LEFT.
- TOP ROW:    points 13-18 on the LEFT of the bar, points 19-24 on the RIGHT.
- Player 2 moves in the opposite direction; their home board is the opposite corner.
{extra_hints}
COUNTING RULES:
- Count checkers on EVERY point. Stacked checkers are common — count carefully.
- Each player starts with exactly 15 checkers. Verify your total for each player.
- Checkers are "off" ONLY if they have been borne off (endgame). If all 15 checkers
  are visible on the board, off must be 0. Do NOT put checkers off unless you are
  certain some are missing from the board entirely.
- If the total you count is less than 15, recount before marking any as off.

Return ONLY valid JSON — no prose, no markdown fences:
{{
  "player1_color": "short color description, e.g. dark brown",
  "player2_color": "short color description, e.g. white",
  "orientation_note": "brief note about orientation used, or empty string",
  "confidence": "high | medium | low",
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
  "bar": [p1_bar_count, p2_bar_count],
  "off": [p1_off_count, p2_off_count]
}}"""

HOME_CORNERS = {
    "bottom-right": "bottom-right",
    "bottom-left":  "bottom-left",
    "top-right":    "top-right",
    "top-left":     "top-left",
}

_RETRIES = 4
_RETRY_DELAYS = [2, 5, 10, 20]  # seconds between attempts


def build_prompt(home_corner: str = "bottom-right", extra_hints: str = "") -> str:
    hint_line = f"Additional context: {extra_hints}\n" if extra_hints.strip() else ""
    return _BOARD_PROMPT_BASE.format(
        home_corner=HOME_CORNERS.get(home_corner, "bottom-right"),
        extra_hints=hint_line,
    )


def analyze_board(
    image_bytes: bytes,
    provider: BoardAnalyzerProvider,
    home_corner: str = "bottom-right",
    extra_hints: str = "",
) -> dict:
    """Send the board image to the provider and return a parsed board-state dict.

    Retries up to _RETRIES times with exponential backoff on transient errors.
    """
    prompt = build_prompt(home_corner=home_corner, extra_hints=extra_hints)
    last_exc = None

    for attempt in range(1, _RETRIES + 1):
        try:
            log.info("Calling %s (attempt %d/%d)", provider.name, attempt, _RETRIES)
            raw = provider.analyze(image_bytes, prompt)
            text = raw.strip()
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
            result = json.loads(text)
            log.info("Provider responded OK (attempt %d)", attempt)
            return result
        except json.JSONDecodeError as exc:
            # Bad JSON is not a transient error — don't retry
            log.error("Provider returned non-JSON: %s", raw[:200])
            raise ValueError(f"Provider returned non-JSON:\n{text}") from exc
        except Exception as exc:
            last_exc = exc
            if attempt < _RETRIES:
                delay = _RETRY_DELAYS[attempt - 1]
                log.warning(
                    "Provider error on attempt %d/%d: %s — retrying in %ds",
                    attempt, _RETRIES, exc, delay,
                )
                time.sleep(delay)
            else:
                log.error("Provider failed after %d attempts: %s", _RETRIES, exc)

    raise RuntimeError(f"AI provider unavailable after {_RETRIES} attempts: {last_exc}") from last_exc


def claude_result_to_board(result: dict, player_is_p1: bool) -> list[int]:
    """Convert provider JSON result to a 26-element board-state list.

    Positive values = player-on-roll checkers, negative = opponent.
    """
    board = [0] * 26

    for pt_str, counts in result["board"].items():
        pt = int(pt_str)
        p1, p2 = int(counts[0]), int(counts[1])
        board[pt] = (p1 - p2) if player_is_p1 else (p2 - p1)

    p1_bar, p2_bar = int(result["bar"][0]), int(result["bar"][1])
    if player_is_p1:
        board[0] = p1_bar
        board[25] = -p2_bar
    else:
        board[0] = p2_bar
        board[25] = -p1_bar

    return board
