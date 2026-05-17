"""Send a (pre-processed) board image to Claude Vision and get a structured
board-state dict back."""

import base64
import json
import re

import anthropic

SYSTEM_PROMPT = """You are an expert backgammon analyst. When shown a photo of a backgammon board,
you return accurate JSON describing the position. You know all standard board designs and handle
varying lighting and camera angles well."""

BOARD_PROMPT = """Carefully analyze this backgammon board image.

BOARD ORIENTATION CONVENTION (used for the JSON output):
- The board has TWO rows of 12 triangular points.
- BOTTOM ROW  (points 1-12):  points 1-6 are on the RIGHT of the bar, points 7-12 on the LEFT.
- TOP ROW (points 13-24): points 13-18 are on the LEFT of the bar, points 19-24 on the RIGHT.
- BAR: the vertical divider in the center.
- This assumes the "current player" has their home board (points 1-6) in the bottom-right.
  If the photo appears to be from the other side, flip your numbering accordingly.

There are exactly two player colors. Count the checkers on EVERY point.
Stacked checkers are common — count all visible and infer the rest from context.
Each player starts with 15 checkers total (some may have borne off by game end).

Return ONLY valid JSON — no prose, no markdown fences:
{
  "player1_color": "short color description, e.g. dark brown",
  "player2_color": "short color description, e.g. white",
  "orientation_note": "brief note if you had to flip or rotate the numbering",
  "confidence": "high | medium | low",
  "board": {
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
  },
  "bar": [p1_bar_count, p2_bar_count],
  "off": [p1_off_count, p2_off_count]
}"""


def analyze_board(
    image_bytes: bytes,
    api_key: str,
    media_type: str = "image/jpeg",
    model: str = "claude-opus-4-7",
) -> dict:
    """Call Claude Vision and return a parsed board-state dict.

    Raises ValueError if the response cannot be parsed as JSON.
    """
    client = anthropic.Anthropic(api_key=api_key)
    image_b64 = base64.standard_b64encode(image_bytes).decode("utf-8")

    response = client.messages.create(
        model=model,
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": image_b64,
                        },
                    },
                    {"type": "text", "text": BOARD_PROMPT},
                ],
            }
        ],
    )

    text = response.content[0].text.strip()

    # Strip markdown code fences if Claude wrapped the JSON anyway
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)

    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Claude returned non-JSON:\n{text}") from exc


def claude_result_to_board(
    result: dict,
    player_is_p1: bool,
) -> list[int]:
    """Convert the Claude JSON result to a 26-element board-state list.

    player_is_p1: True if the player on roll is player1 in the Claude JSON.
    Positive values = player-on-roll checkers, negative = opponent.
    """
    board = [0] * 26

    for pt_str, counts in result["board"].items():
        pt = int(pt_str)
        p1, p2 = int(counts[0]), int(counts[1])
        if player_is_p1:
            board[pt] = p1 - p2  # net: positive = player, negative = opp
        else:
            board[pt] = p2 - p1

    # Bar
    p1_bar, p2_bar = int(result["bar"][0]), int(result["bar"][1])
    if player_is_p1:
        board[0] = p1_bar    # player bar (positive = player)
        board[25] = -p2_bar  # opponent bar (negative = opponent)
    else:
        board[0] = p2_bar
        board[25] = -p1_bar

    return board
