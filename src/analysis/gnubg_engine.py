"""gnubg subprocess wrapper.

Each analysis spawns gnubg, pipes in the commands, reads all output to EOF,
then parses the result.  No prompt detection, no persistent process, no
threading — just subprocess.run.

gnubg command notes (verified against gnubg 1.07/1.08):
  set board <14-char position-id>   — load checker positions
  set matchid <12-char match-id>    — load match state (cube, scores, dice, turn)
  hint                               — list best moves for current position/dice
  quit                               — exit
"""

import logging
import re
import subprocess
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


@dataclass
class Move:
    rank: int
    notation: str
    equity: float
    method: str = ""
    probabilities: str = ""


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
    raw_output: str = ""


class GnubgEngine:
    def __init__(self, gnubg_path: str = "gnubg", default_plies: int = 2):
        self._path = gnubg_path
        self._default_plies = default_plies

    def analyze(self, gnubg_id: str, plies: int | None = None) -> AnalysisResult:
        """Analyze a position given a '<position_id>:<match_id>' string."""
        parts = gnubg_id.split(":")
        if len(parts) != 2:
            raise ValueError(f"Expected 'posid:matchid', got: {gnubg_id!r}")
        position_id, match_id = parts

        plies = plies if plies is not None else self._default_plies
        commands = "\n".join([
            f"set evaluation chequerplay evaluation plies {plies}",
            f"set evaluation cubedecision evaluation plies {plies}",
            f"set matchid {match_id}",
            f"set board {position_id}",
            "hint",
            "quit",
        ]) + "\n"

        log.info("gnubg: running analysis for %s", gnubg_id)
        log.debug("gnubg stdin:\n%s", commands)

        try:
            proc = subprocess.run(
                [self._path, "--tty"],
                input=commands,
                capture_output=True,
                text=True,
                timeout=120,
            )
        except FileNotFoundError:
            raise RuntimeError(f"gnubg not found at {self._path!r}")
        except subprocess.TimeoutExpired:
            raise TimeoutError("gnubg did not complete within 120s")

        output = proc.stdout + proc.stderr
        log.debug("gnubg output:\n%s", output)

        moves = _parse_moves(output)
        cube = _parse_cube_action(output)
        cube_eqs = _parse_cube_equities(output)
        log.info("gnubg: %d moves parsed, cube_action=%r", len(moves), cube)
        if not moves and not cube:
            log.warning("gnubg: no moves parsed — raw output:\n%s", output)

        return AnalysisResult(moves=moves, cube_action=cube,
                              cube_equities=cube_eqs, raw_output=output)

    # kept for API compatibility
    def alive(self) -> bool:
        return True

    def close(self) -> None:
        pass

    def restart(self) -> None:
        pass


# ── Output parsing ────────────────────────────────────────────────────────────

# Matches lines like:
#   " 1. Eval           13/11 6/5                      Eq.: +0.156"
#   " 1. Cubeful 0-ply  8/5 6/5                        Eq.: +0.200"
_MOVE_RE = re.compile(
    r"^\s*(\d+)\.\s+(.+?)\s{2,}Eq\.:\s*([+-]?\d+\.\d+)",
    re.MULTILINE,
)

_PROB_RE = re.compile(
    r"^\s+([\d. -]+(?:CL|MWC)?)",
    re.MULTILINE,
)

_CUBE_RE = re.compile(r"(?:Proper|Correct) cube action:\s*(.+)", re.IGNORECASE)

# Cubeful equities block: "1. No double    +0.133"  "2. Double, pass  +1.000  (+0.867)"
_CUBEFUL_SECTION_RE = re.compile(
    r"Cubeful equities:\s*\n((?:[ \t]*\d+\..*\n?)+)",
    re.IGNORECASE,
)
_CUBEFUL_LINE_RE = re.compile(
    r"^\s*(\d+)\.\s+(.+?)\s{2,}([+-]?\d+\.\d+)",
)

# Within a move line, notation is everything after the method/ply label.
# "Cubeful 0-ply  8/5 6/5" → method="Cubeful 0-ply", notation="8/5 6/5"
# "Eval           13/11 6/5" → method="Eval", notation="13/11 6/5"
_METHOD_NOTATION_RE = re.compile(r'^((?:Cubeful\s+\S+-ply|\w+))\s+(.+)$')


def _parse_moves(text: str) -> list[Move]:
    moves = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = _MOVE_RE.match(line)
        if not m:
            continue
        rank = int(m.group(1))
        body = m.group(2).strip()
        equity = float(m.group(3))

        mn = _METHOD_NOTATION_RE.match(body)
        if mn:
            method = mn.group(1).strip()
            notation = mn.group(2).strip()
        else:
            method = ""
            notation = body

        prob = ""
        if i + 1 < len(lines):
            pm = _PROB_RE.match(lines[i + 1])
            if pm:
                prob = pm.group(1).strip()

        moves.append(Move(rank=rank, method=method, notation=notation,
                          equity=equity, probabilities=prob))
    return moves


def _parse_cube_action(text: str) -> str:
    m = _CUBE_RE.search(text)
    return m.group(1).strip() if m else ""


def _parse_cube_equities(text: str) -> list[CubeEquity]:
    sm = _CUBEFUL_SECTION_RE.search(text)
    if not sm:
        return []
    equities = []
    for lm in _CUBEFUL_LINE_RE.finditer(sm.group(1)):
        equities.append(CubeEquity(
            rank=int(lm.group(1)),
            action=lm.group(2).strip(),
            equity=float(lm.group(3)),
        ))
    return equities
