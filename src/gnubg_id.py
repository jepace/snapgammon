"""GNU Backgammon Position ID and Match ID encoding.

Spec: https://www.gnu.org/software/gnubg/manual/html_node/
      A-technical-description-of-the-Position-ID.html
      A-technical-description-of-the-Match-ID.html

Position ID (14 chars): 80-bit little-endian blob, base64-encoded, padding stripped.

  This is a SINGLE CONTINUOUS bitstream (not two independently-padded 40-bit
  halves — an earlier version of this file assumed that, and it silently
  produced a corrupt ID for any position where either player had already
  borne a checker off, because that player's run then takes fewer than 40
  bits and the next player's data starts wherever the stream actually left
  off, not at a fixed bit-40 boundary):

    for player in (opponent, on-roll):     # opponent's runs first (low bits)
        for pt in pt1..pt24, then bar:     # bar LAST
            write n '1' bits (n = checkers on that point), then one '0' bit

  Bits are stored LSB-first, packed into a 10-byte (80-bit) little-endian
  buffer, left over bits at the end zero-padded. Verified against gnubg's
  own reported Position ID for both the standard starting position (full
  board, no bear-off — the fixed-40-bit-lane bug happened to coincide with
  the correct answer here, which is how it went unnoticed) and a bear-off
  position (where the two disagree).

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

def _write_runs(bits: list[int], bar: int, pts: list[int]) -> None:
    """Append one player's run-length-encoded checker positions to `bits`.

    pts: list of 24 ints — pts[0] = point 1 (home), pts[23] = point 24 (start).
    Encoding order: pt1, pt2, …, pt24, bar (bar is LAST). For each slot with
    n checkers, appends n '1' bits then one '0' bit — NOT padded to a fixed
    width, so the next player's runs start immediately after this player's
    last terminator bit.
    """
    for count in pts:   # points 1-24 first
        bits.extend([1] * count)
        bits.append(0)
    bits.extend([1] * bar)   # bar last
    bits.append(0)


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

    # gnubg writes the OPPONENT's runs first (low bits), then the on-roll
    # player's (continuing the same bitstream, not a fixed 40-bit boundary)
    # — verified against gnubg's own output. Writing the on-roll player
    # first makes gnubg analyse the wrong player's moves.
    bits: list[int] = []
    _write_runs(bits, p1_bar, p1_pts)
    _write_runs(bits, p0_bar, p0_pts)
    if len(bits) > 80:
        raise ValueError("board has too many checkers to encode (>15 for one side)")
    bits.extend([0] * (80 - len(bits)))

    value = 0
    for i, b in enumerate(bits):
        if b:
            value |= 1 << i
    raw = value.to_bytes(10, "little")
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


# ── Combined encoder ─────────────────────────────────────────────────────────

def generate_gnubg_id(board: list[int], match: dict) -> str:
    """Return the full GNU Backgammon ID string: '<position_id>:<match_id>'."""
    pos_id = board_to_gnubg_position_id(board)
    match_id = match_to_gnubg_match_id(match)
    return f"{pos_id}:{match_id}"


# ── Decoders ─────────────────────────────────────────────────────────────────

def _read_runs(bits: list[int], pos: int) -> tuple[int, list[int], int]:
    """Reverse of _write_runs. Returns (bar, pts, next_pos) reading from `bits`
    starting at `pos` — continuing wherever the previous player's stream left
    off, not a fixed 40-bit boundary (see module docstring)."""
    pts = []
    for _ in range(24):
        count = 0
        while pos < len(bits) and bits[pos]:
            count += 1
            pos += 1
        pos += 1  # skip terminating 0
        pts.append(count)
    bar = 0
    while pos < len(bits) and bits[pos]:
        bar += 1
        pos += 1
    pos += 1  # skip terminating 0
    return bar, pts, pos  # bar, pts[0..23], next_pos


def decode_gnubg_position_id(pos_id: str) -> list[int]:
    """Decode a 14-char GNU BG position ID into a 26-element board.

    Returns board in player-on-roll perspective (positive=on-roll player).
    """
    padded = pos_id + "=" * ((4 - len(pos_id) % 4) % 4)
    raw = base64.b64decode(padded)
    value = int.from_bytes(raw, "little")
    bits = [(value >> i) & 1 for i in range(80)]

    p1_bar, p1_pts, next_pos = _read_runs(bits, 0)   # opponent — written first
    p0_bar, p0_pts, _        = _read_runs(bits, next_pos)  # on-roll — continues stream

    # p1's own point i = p0's point (25-i), so p1's checkers at p0's point j
    # = p1_pts[(25-j)-1] = p1_pts[24-j]
    board = [0] * 26
    board[0]  = p0_bar
    board[25] = -p1_bar
    for j in range(1, 25):
        board[j] = p0_pts[j - 1] - p1_pts[24 - j]
    return board


def decode_gnubg_match_id(match_id: str) -> dict:
    """Decode a 12-char GNU BG match ID.

    Returns: cube_value, cube_owner (-1/0/1 relative to on-roll player),
    dice, p1_score (on-roll), p2_score (opponent), is_crawford, match_length.
    """
    padded = match_id + "=" * ((4 - len(match_id) % 4) % 4)
    bits = int.from_bytes(base64.b64decode(padded), "little")

    def get(start: int, length: int) -> int:
        return (bits >> start) & ((1 << length) - 1)

    cube_log2       = get(0,  4)
    cube_owner_bits = get(4,  2)
    crawford        = get(7,  1)
    die1            = get(15, 3)
    die2            = get(18, 3)
    match_length    = get(21, 15)
    p0_score        = get(36, 15)  # on-roll player's score
    p1_score_raw    = get(51, 15)  # opponent's score

    # 11=centered, 01=player1(on-roll) owns, 00=player0(opponent) owns
    if cube_owner_bits == 0b11:
        cube_owner = 0
    elif cube_owner_bits == 0b01:
        cube_owner = 1    # on-roll player owns
    else:
        cube_owner = -1   # opponent owns

    return {
        "cube_value":   1 << cube_log2,
        "cube_owner":   cube_owner,
        "dice":         f"{die1}{die2}" if die1 and die2 else "00",
        "p1_score":     p0_score,
        "p2_score":     p1_score_raw,
        "is_crawford":  bool(crawford),
        "match_length": match_length,
    }


def decode_gnubg_id(gnubg_id_str: str) -> tuple[list[int], dict]:
    """Decode a full GNU BG ID string ('posid:matchid' or just 'posid').

    Returns (board, match) in player-on-roll perspective.
    match.turn is always 1 (on-roll player is White by our encoding convention).
    """
    parts = gnubg_id_str.strip().split(":")
    pos_id = parts[0]
    if len(pos_id) != 14:
        raise ValueError(f"GNU BG position ID must be 14 chars (got {len(pos_id)})")

    board = decode_gnubg_position_id(pos_id)

    if len(parts) >= 2 and len(parts[1]) == 12:
        match = decode_gnubg_match_id(parts[1])
    else:
        match = {"cube_value": 1, "cube_owner": 0, "dice": "00",
                 "p1_score": 0, "p2_score": 0, "is_crawford": False, "match_length": 0}

    match["turn"] = 1  # on-roll player is always White in our encoding
    return board, match
