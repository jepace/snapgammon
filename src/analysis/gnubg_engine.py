"""gnubg text-mode wrapper.

Pipes commands to `gnubg --tty -q` via stdin and parses the text output.
This is necessary because gnubg's embedded Python API (`gnubg -p`) does not
honour the ply setting in gnubg.hint() — it ignores `set evaluation ... plies`
and returns stale cached results regardless of what was requested.

The text interface correctly evaluates at 0–4 ply (gnubg's static maximum;
setting 5+ falls back silently to 4-ply).

Two analysis paths, chosen automatically from the output:
- Move (chequer) decisions — dice rolled: ranked moves with win probabilities.
- Cube decisions — no dice: gnubg outputs "Cube analysis" with cubeless
  equity, win probs, and cubeful equities per action.
"""

import logging
import re
import subprocess

from analysis.base import AnalysisEngine, AnalysisResult, CubeEquity, Move
from gnubg_id import generate_gnubg_id

log = logging.getLogger(__name__)

_COMMANDS = """\
set jacoby {jacoby}
set evaluation chequerplay evaluation cubeful on
set evaluation chequerplay evaluation plies {plies}
set evaluation cubedecision evaluation cubeful on
set evaluation cubedecision evaluation plies {plies}
set matchid {match_id}
set board {position_id}
hint
quit
"""

# ── Regex patterns ─────────────────────────────────────────────────────────────

# "    1. Cubeful 4-ply    6/1*                         Eq.: +1.153"
_MOVE_RE = re.compile(
    r'^\s+(\d+)\.\s+Cube(?:ful|less)\s+\S+\s+(.+?)\s{2,}Eq\.: ([+-][\d.]+)'
)

# "       0.781 0.354 0.011 - 0.219 0.027 0.001"
_PROBS_RE = re.compile(
    r'^\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+-\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)'
)

# "4-ply cubeless equity +0.076 (Money: +0.077)"
_CUBELESS_EQ_RE = re.compile(r'cubeless equity ([+-][\d.]+)')

# "1. No double           +0.113"
# "1. No double           +0.099"
# "2. Double, pass        +1.000  (+0.901)"
# Action label is captured loosely so non-standard phrasings still match:
# "Redouble, take", "No redouble", "Too good to double, pass", "Double, beaver", …
_CUBE_EQ_RE = re.compile(
    r'^\s*(\d+)\.\s+(.+?)\s{2,}([+-][\d.]+)'
)

# "Proper cube action: No double, take (24.0%)"
_CUBE_ACTION_RE = re.compile(r'Proper cube action:\s+(.+)')


# ── Data classes ───────────────────────────────────────────────────────────────
#
# Re-exported from .base so `from analysis.gnubg_engine import AnalysisResult`
# keeps working; the definitions themselves are engine-neutral and live there.


# ── Engine ─────────────────────────────────────────────────────────────────────

class GnubgEngine(AnalysisEngine):
    def __init__(self, gnubg_path: str = "gnubg", default_plies: int = 4):
        self._path = gnubg_path
        self._default_plies = default_plies

    @property
    def name(self) -> str:
        return "gnubg"

    def _run(self, commands: str, timeout: int = 120) -> str:
        """Pipe commands to gnubg --tty -q and return stdout."""
        try:
            proc = subprocess.run(
                [self._path, "--tty", "-q"],
                input=commands,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError:
            raise RuntimeError(f"gnubg not found at {self._path!r}")
        except subprocess.TimeoutExpired:
            raise TimeoutError(f"gnubg timed out after {timeout}s")
        log.debug("gnubg stdout length: %d", len(proc.stdout))
        if proc.stderr.strip():
            log.warning("gnubg stderr: %s", proc.stderr.strip())
        return proc.stdout

    def analyze(self, board: list[int], match: dict,
                plies: int | None = None) -> AnalysisResult:
        """Analyze a position given the canonical board + match state."""
        return self.analyze_id(
            generate_gnubg_id(board, match),
            plies=plies,
            is_jacoby=bool(match.get("is_jacoby", True)),
        )

    def analyze_id(self, gnubg_id: str, plies: int | None = None,
                   is_jacoby: bool = True) -> AnalysisResult:
        """Analyze a position given a '<position_id>:<match_id>' string."""
        parts = gnubg_id.split(":")
        if len(parts) != 2:
            raise ValueError(f"Expected 'posid:matchid', got: {gnubg_id!r}")
        position_id, match_id = parts
        plies = plies if plies is not None else self._default_plies
        plies = min(max(plies, 0), 4)  # 4 is gnubg's effective static maximum

        commands = _COMMANDS.format(
            jacoby="on" if is_jacoby else "off",
            plies=plies, match_id=match_id, position_id=position_id,
        )

        log.debug("gnubg: analyzing %s at %d plies", gnubg_id, plies)
        output = self._run(commands)

        if not output.strip():
            log.warning("gnubg: empty output for %s", gnubg_id)
            return AnalysisResult()

        result = _parse(output, plies)
        log.debug("gnubg: %d moves, cube_action=%r", len(result.moves), result.cube_action)
        if not result.moves and not result.cube_action:
            log.warning("gnubg: no moves or cube action for %s", gnubg_id)
        return result


# ── Parsing ────────────────────────────────────────────────────────────────────

def _probs_str(vals: list[float]) -> str:
    w, wg, wbg, l, lg, lbg = vals
    return f"{w:.3f} {wg:.3f} {wbg:.3f} - {l:.3f} {lg:.3f} {lbg:.3f}"


def _parse(output: str, plies: int) -> AnalysisResult:
    if "Cube analysis" in output:
        return _parse_cube(output, plies)
    return _parse_chequer(output, plies)


def _parse_chequer(output: str, plies: int) -> AnalysisResult:
    moves: list[Move] = []
    win_probs: list[float] = []
    lines = output.splitlines()

    for i, line in enumerate(lines):
        m = _MOVE_RE.match(line)
        if not m:
            continue
        rank = int(m.group(1))
        notation = m.group(2).strip()
        equity = float(m.group(3))
        probs: list[float] = []
        if i + 1 < len(lines):
            pm = _PROBS_RE.match(lines[i + 1])
            if pm:
                probs = [float(pm.group(k)) for k in range(1, 7)]
        if rank == 1 and probs:
            win_probs = probs
        moves.append(Move(
            rank=rank,
            notation=notation,
            equity=equity,
            probabilities=_probs_str(probs) if probs else "",
        ))

    return AnalysisResult(moves=moves, win_probs=win_probs, cubeless_plies=plies)


def _parse_cube(output: str, plies: int) -> AnalysisResult:
    cubeless_equity: float | None = None
    win_probs: list[float] = []
    actions: list[tuple[str, float]] = []  # (label, equity) in gnubg's rank order
    cube_action = ""
    lines = output.splitlines()

    for i, line in enumerate(lines):
        m = _CUBELESS_EQ_RE.search(line)
        if m:
            cubeless_equity = float(m.group(1))
            if i + 1 < len(lines):
                pm = _PROBS_RE.match(lines[i + 1])
                if pm:
                    win_probs = [float(pm.group(k)) for k in range(1, 7)]
            continue

        m = _CUBE_EQ_RE.match(line)
        if m:
            actions.append((m.group(2).strip(), float(m.group(3))))
            continue

        m = _CUBE_ACTION_RE.search(line)
        if m:
            cube_action = m.group(1).strip()

    cube_equities = [
        CubeEquity(rank=r, action=a, equity=e)
        for r, (a, e) in enumerate(actions, 1)
    ]

    # gnubg lists the optimal cube action first (rank 1); the parenthetical
    # diffs on the other lines are all relative to it. So the rank-1 equity is
    # the authoritative optimal (cf[0]). This is far more robust than matching
    # the "Proper cube action:" prose, which varies wildly ("too good to
    # double", "redouble", "beaver", "optional double", …) and would otherwise
    # leave the optimal — and thus the colours and relative diffs — undefined.
    cube_optimal_equity = actions[0][1] if actions else None

    return AnalysisResult(
        cube_action=cube_action,
        cube_equities=cube_equities,
        cube_optimal_equity=cube_optimal_equity,
        cubeless_equity=cubeless_equity,
        cubeless_plies=plies,
        win_probs=win_probs,
    )
