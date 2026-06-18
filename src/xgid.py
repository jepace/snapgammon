"""XGID string encoding for backgammon positions.

Board state convention:
  board[0]    = player's bar  (positive = player checkers on bar)
  board[1-24] = points 1-24  (positive = player, negative = opponent)
  board[25]   = opponent's bar (negative = opponent checkers on bar)

"Player" always means the player on roll.

XGID position string (26 chars) — XG's format:
  char 0       = opponent bar  (lowercase letters, negative values)
  char 1..24   = points 1→24  (pt1 = player ace-point, pt24 = far point)
  char 25      = player bar    (uppercase letters, positive values)

Uppercase letter = player (on-roll) checker count (A=1, B=2, ..., O=15)
Lowercase letter = opponent checker count (a=1, b=2, ..., o=15)
'-' = empty
"""


def _encode_point(count: int) -> str:
    if count == 0:
        return "-"
    if count > 0:
        return chr(ord("A") + count - 1)
    return chr(ord("a") + abs(count) - 1)


def board_to_position_string(board: list[int]) -> str:
    """Convert 26-element board state to the 26-char XGID position string."""
    chars = [_encode_point(board[25])]          # opponent bar  (XG pos[0])
    for i in range(1, 25):                      # points 1 → 24 (pt1=ace, pt24=far)
        chars.append(_encode_point(board[i]))
    chars.append(_encode_point(board[0]))       # player bar    (XG pos[25])
    return "".join(chars)


def generate_xgid(board: list[int], match: dict) -> str:
    """Generate a full XGID string.

    match keys (all optional, with defaults):
      cube_value   int  1/2/4/8/16/32/64  (default 1)
      cube_owner   int  -1=opponent, 0=center, 1=player  (default 0)
      turn         int  1=player on roll, -1=opponent  (default 1)
      dice         str  e.g. "31" or "00" for no dice yet  (default "00")
      p1_score     int  (default 0)
      p2_score     int  (default 0)
      is_crawford  bool (default False)
      match_length int  0=money game  (default 0)
    """
    pos = board_to_position_string(board)
    cube_value = match.get("cube_value", 1)
    cube_owner = match.get("cube_owner", 0)
    turn = match.get("turn", 1)
    dice = match.get("dice", "00")
    p1_score = match.get("p1_score", 0)
    p2_score = match.get("p2_score", 0)
    crawford = 1 if match.get("is_crawford", False) else 0
    jacoby = 1 if match.get("is_jacoby", False) else 0
    match_length = match.get("match_length", 0)
    return f"XGID={pos}:{cube_value}:{cube_owner}:{turn}:{dice}:{p1_score}:{p2_score}:{crawford}:{jacoby}:{match_length}"


def starting_position() -> list[int]:
    """Standard backgammon starting position from player-on-roll's perspective."""
    board = [0] * 26
    # Player checkers (positive)
    board[24] = 2
    board[13] = 5
    board[8] = 3
    board[6] = 5
    # Opponent checkers (negative)
    board[1] = -2
    board[12] = -5
    board[17] = -3
    board[19] = -5
    return board


def decode_xgid(xgid_str: str) -> tuple[list[int], dict]:
    """Decode an XGID string into a 26-element board and match dict.

    The board is in player-on-roll perspective (positive=on-roll player).
    match keys: cube_value, cube_owner (-1/0/1), turn (1=White on roll),
                dice, p1_score, p2_score, is_crawford, match_length.
    """
    s = xgid_str.strip()
    if s.upper().startswith("XGID="):
        s = s[5:]
    parts = s.split(":")
    if len(parts) < 9:
        raise ValueError(f"XGID needs ≥9 colon-separated fields, got {len(parts)}")

    pos = parts[0]
    if len(pos) != 26:
        raise ValueError(f"XGID position string must be 26 chars (got {len(pos)})")

    def decode_char(c: str) -> int:
        if c == "-": return 0
        if c.isupper(): return ord(c) - ord("A") + 1
        if c.islower(): return -(ord(c) - ord("a") + 1)
        return 0

    def safe_int(val: str, default: int = 0) -> int:
        try: return int(val)
        except (ValueError, TypeError): return default

    # char 0 = opponent bar; char k (1-24) = point k; char 25 = player bar
    board = [0] * 26
    board[25] = decode_char(pos[0])             # opponent bar
    for i in range(1, 25):
        board[i] = decode_char(pos[i])          # points 1 → 24
    board[0]  = decode_char(pos[25])            # player bar

    raw_cube = safe_int(parts[1], 1)
    match = {
        "cube_value":  max(1, raw_cube),
        "cube_owner":  safe_int(parts[2], 0),
        "turn":        safe_int(parts[3], 1),
        "dice":        parts[4] if len(parts[4]) == 2 and parts[4].isdigit() else "00",
        "p1_score":    safe_int(parts[5], 0) if len(parts) > 5 else 0,
        "p2_score":    safe_int(parts[6], 0) if len(parts) > 6 else 0,
        "is_crawford": bool(safe_int(parts[7], 0)) if len(parts) > 7 else False,
        "is_jacoby":   bool(safe_int(parts[8], 0)) if len(parts) > 8 else False,
        "match_length": safe_int(parts[9], 0) if len(parts) > 9 else 0,
    }
    return board, match


def flip_board(board: list[int]) -> list[int]:
    """Swap perspectives: player becomes opponent and vice versa.

    Used when the detected player1 is actually the opponent-on-roll.
    """
    flipped = [0] * 26
    flipped[0] = -board[25]   # player bar ← opponent bar (negated)
    flipped[25] = -board[0]   # opponent bar ← player bar (negated)
    for i in range(1, 25):
        flipped[i] = -board[25 - i]
    return flipped
