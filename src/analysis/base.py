"""The engine-neutral analysis contract.

Everything downstream of an analysis — the move list, the colour coding, the
arrows, the saved `analysis` blob in meta.json — depends only on the types in
this module, never on which engine produced them. That keeps swapping or
comparing engines a question of writing one adapter, not of touching the app.

An engine takes the canonical internal position (a 26-element board plus a
match-state dict) rather than an engine-specific position string. Encoding to
whatever format a given engine wants is that engine's own business: gnubg
needs a Position/Match ID pair, while a library engine may want the board
array as-is.

Board convention (same as everywhere else in the app):
    board[0]     on-roll player's bar
    board[1..24] points; positive = on-roll player, negative = opponent
    board[25]    opponent's bar (stored negative)

Match dict keys (same ones generate_xgid / generate_gnubg_id take):
    cube_value   int   1/2/4/8/…        cube_owner   int  1=player 0=centre -1=opp
    dice         str   "XY" or "00"     turn         int
    p1_score     int   on-roll player   p2_score     int  opponent
    is_crawford  bool                   is_jacoby    bool
    match_length int   0 = money game
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class Move:
    rank: int
    notation: str          # "24/18 13/11" — parsed for the board arrows
    equity: float
    probabilities: str = ""  # "W Wg Wbg - L Lg Lbg", already formatted


@dataclass
class CubeEquity:
    rank: int
    action: str
    equity: float


@dataclass
class AnalysisResult:
    moves: list[Move] = field(default_factory=list)
    cube_action: str = ""
    cube_equities: list[CubeEquity] = field(default_factory=list)
    cube_optimal_equity: float | None = None  # equity of the recommended action
    cubeless_equity: float | None = None
    cubeless_plies: int = 0
    win_probs: list[float] = field(default_factory=list)  # W Wg Wbg L Lg Lbg


class AnalysisEngine(ABC):
    """Minimal interface for a backgammon analysis engine."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Short identifier shown in the UI, e.g. 'gnubg'."""

    @abstractmethod
    def analyze(self, board: list[int], match: dict,
                plies: int | None = None) -> AnalysisResult:
        """Analyze a position.

        Dice in `match` decide which kind of answer comes back: with dice
        rolled the result carries ranked `moves`; without them it carries the
        cube decision. An engine that cannot answer returns an empty
        AnalysisResult rather than raising, so a failure degrades to "no
        analysis" instead of breaking the page.
        """
