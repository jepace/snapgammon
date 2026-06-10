"""GNU Backgammon Position ID and Match ID encoding.

Spec: https://www.gnu.org/software/gnubg/manual/html_node/
      A-technical-description-of-the-Position-ID.html
      A-technical-description-of-the-Match-ID.html

Position ID (14 chars): 80-bit little-endian blob, base64-encoded, padding stripped.
  Bits  0-39: opponent (not on roll) checker positions
  Bits 40-79: player on roll checker positions

  Each 40-bit block is built by iterating through positions bar(0), pt1 … pt24.
  For each position with n checkers: write n '1' bits then one '0' bit.
  Pad to 40 bits with zeros.  Bits are stored LSB-first within each byte.

  Player 1's checkers are encoded from *their own* perspective, so their point i
  equals player 0's point (25 - i).

Match ID (12 chars): 72-bit little-endian blob, base64-encoded (no padding needed).
  Bits  0-3 : log2(cube_value)        e.g. 8-cube → 3
  Bits  4-5 : cube owner              00=player0, 01=player1, 11=centered
  Bit   6   : turn                    0=player0, 1=player1
  Bit   7   : Crawford flag
  Bits  8-10: game state              001=playing (always 1 for snapgammon)
  Bit   11  : player deciding         (0 for normal play)
  Bit   12  : double being offered    (0 unless cube action in progress)
  Bits 13-14: resignation             00=none, 01=single, 10=gammon, 11=backgammon
  Bits 15-17: die 1                   0=not rolled, 1-6=value
  Bits 18-20: die 2                   0=not rolled, 1-6=value
  Bits 21-35: match length            (0 = money game)
  Bits 36-50: player 0 score
  Bits 51-65: player 1 score
  Bits 66-71: unused zeros
"""

import base64
import math


# ── Position ID ───────────────────────────────────────────────────────────────

def _encode_player_40(bar: int, pts: list[int]) -> int:
    """Return a 40-bit integer encoding one player's checker positions.

    bar: checkers on the bar (>= 0).
    pts: list of 24 ints — pts[0] = point 1 (home), pts[23] = point 24 (start).
    Bits are placed LSB-first (bit 0 = first bit written).

    Encoding order: pt1, pt2, …, pt24, bar  (bar is LAST, not first).
    """
    value = 0
    bit = 0

    def write(n_checkers: int) -> None:
        nonlocal value, bit
        for _ in range(n_checkers):
            value |= 1 << bit
            bit += 1
        bit += 1  # advance: write implicit 0

    for count in pts:   # points 1-24 first
        write(count)
    write(bar)          # bar last
    return value


def board_to_gnubg_position_id(board: list[int]) -> str:
    """Encode a 26-element board state into a 14-character GNU BG Position ID.

    board[0]    = player-on-roll bar
    board[1-24] = points 1-24 (positive = player, negative = opponent)
    board[25]   = opponent bar (stored as negative)
    """
    # Player 0 (on roll): positive checker counts
    p0_bar = max(0, board[0])
    p0_pts = [max(0, board[i]) for i in range(1, 25)]

    # Player 1 (opponent): negative values, mirrored perspective
    # Player 1's point i = player 0's point (25 - i)
    p1_bar = max(0, -board[25])
    p1_pts = [max(0, -board[25 - i]) for i in range(1, 25)]

    p0_bits = _encode_player_40(p0_bar, p0_pts)
    p1_bits = _encode_player_40(p1_bar, p1_pts)

    # gnubg stores the player ON ROLL in the HIGH 40 bits (bits 40-79) and the
    # opponent in the low 40 bits — verified against gnubg's own output. Encoding
    # the on-roll player low makes gnubg analyse the wrong player's moves.
    combined = p1_bits | (p0_bits << 40)
    raw = combined.to_bytes(10, "little")
    return base64.b64encode(raw).decode().rstrip("=")


# ── Match ID ──────────────────────────────────────────────────────────────────

def match_to_gnubg_match_id(match: dict) -> str:
    """Encode a match-state dict into a 12-character GNU BG Match ID.

    match keys (same as for generate_xgid):
      cube_value   int  1/2/4/8/16/32/64  (default 1)
      cube_owner   int  1=player, 0=center, -1=opponent  (default 0)
      dice         str  "XY" or "00"  (default "00")
      p1_score     int  player-on-roll score  (default 0)
      p2_score     int  opponent score  (default 0)
      is_crawford  bool (default False)
      match_length int  0=money  (default 0)
    """
    cube_log2 = int(math.log2(max(1, match.get("cube_value", 1))))

    cube_owner = match.get("cube_owner", 0)
    # On-roll player is always player1 (HIGH 40 bits); turn bit=1 selects player1.
    # gnubg: 00=player0 owns, 01=player1 owns, 11=centered
    if cube_owner == 0:
        cube_owner_bits = 0b11
    elif cube_owner == 1:
        cube_owner_bits = 0b01  # player on roll = player1 owns
    else:
        cube_owner_bits = 0b00  # opponent = player0 owns

    # turn=1: player1 (HIGH bits) is on roll — consistent with our position encoding
    turn = 1
    crawford = 1 if match.get("is_crawford", False) else 0
    game_state = 0b001  # playing

    dice_str = match.get("dice", "00")
    if dice_str and dice_str != "00" and len(dice_str) == 2 and dice_str.isdigit():
        die1, die2 = int(dice_str[0]), int(dice_str[1])
    else:
        die1, die2 = 0, 0

    # player_deciding=1 when dice are rolled and player is choosing a move
    player_deciding = 1 if (die1 or die2) else 0

    match_length = match.get("match_length", 0)
    p0_score = match.get("p1_score", 0)   # p1_score = player-on-roll = player 1
    p1_score = match.get("p2_score", 0)

    bits = 0

    def set_bits(value: int, start: int, length: int) -> None:
        nonlocal bits
        bits |= (value & ((1 << length) - 1)) << start

    set_bits(cube_log2,       0,  4)
    set_bits(cube_owner_bits, 4,  2)
    set_bits(turn,            6,  1)
    set_bits(crawford,        7,  1)
    set_bits(game_state,      8,  3)
    set_bits(player_deciding, 11,  1)  # 1 when dice rolled, player choosing move
    set_bits(0,              12,  1)   # double_offered: unused
    set_bits(0,              13,  2)   # resignation: none
    set_bits(die1,           15,  3)
    set_bits(die2,           18,  3)
    set_bits(match_length,   21, 15)
    set_bits(p0_score,       36, 15)
    set_bits(p1_score,       51, 15)
    # bits 66-71: zero padding

    raw = bits.to_bytes(9, "little")
    # 9 bytes = exactly 12 base64 chars, no padding
    return base64.b64encode(raw).decode().rstrip("=")


# ── Combined ──────────────────────────────────────────────────────────────────

def generate_gnubg_id(board: list[int], match: dict) -> str:
    """Return the full GNU Backgammon ID string: '<position_id>:<match_id>'."""
    pos_id = board_to_gnubg_position_id(board)
    match_id = match_to_gnubg_match_id(match)
    return f"{pos_id}:{match_id}"
