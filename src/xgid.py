"""XGID string encoding for backgammon positions.

Board state convention:
  board[0]    = player's bar  (positive = player checkers on bar)
  board[1-24] = points 1-24  (positive = player, negative = opponent)
  board[25]   = opponent's bar (negative = opponent checkers on bar)

"Player" always means the player on roll.

XGID position string (26 chars): built as
  bar_player, point_24, point_23, ..., point_1, bar_opponent
so char 0 encodes board[0], char 1 encodes board[24], ..., char 24 encodes board[1], char 25 encodes board[25].

Uppercase letter = player checker count (A=1, B=2, ..., O=15)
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
    chars = [_encode_point(board[0])]           # player bar
    for i in range(24, 0, -1):                  # points 24 down to 1
        chars.append(_encode_point(board[i]))
    chars.append(_encode_point(board[25]))       # opponent bar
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
    match_length = match.get("match_length", 0)
    return f"XGID={pos}:{cube_value}:{cube_owner}:{turn}:{dice}:{p1_score}:{p2_score}:{crawford}:{match_length}:10"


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
