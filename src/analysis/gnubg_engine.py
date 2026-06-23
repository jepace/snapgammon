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
    std_error: float = 0.0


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
    cubeless_equity: float | None = None
    cubeless_plies: int = 0
    win_probs: list[float] = field(default_factory=list)  # W Wg Wbg L Lg Lbg
    raw_output: str = ""


def _enrich_std_errors(text: str, moves: list) -> None:
    """Parse rollout standard errors and attach them to Move objects."""
    rank_map = {m.rank: m for m in moves}
    for m in _ROLLOUT_SE_RE.finditer(text):
        rank = int(m.group(1))
        if rank in rank_map:
            rank_map[rank].std_error = float(m.group(2))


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

        # Hint quality settings live in ~/.gnubg/gnubgrc on the server:
        #   set evaluation chequerplay evaluation cubeful on
        #   set evaluation cubedecision evaluation cubeful on
        #   set evaluation chequerplay evaluation noise 0.000
        #   set evaluation cubedecision evaluation noise 0.000
        #   set evaluation chequerplay evaluation deterministic on
        #   set evaluation cubedecision evaluation deterministic on
        #   set evaluation movefilter 1 0 0 16 0.32   (16 candidates/0.32 equity,
        #   set evaluation movefilter 2 0 0 16 0.32    wider than default 8/0.16)
        #   set evaluation movefilter 2 1 -1 0 0
        #   set evaluation movefilter 3 0 0 16 0.32
        #   set evaluation movefilter 3 1 -1 0 0
        #   set evaluation movefilter 3 2 0 4 0.08
        #   set evaluation movefilter 4 0 0 16 0.32
        #   set evaluation movefilter 4 1 -1 0 0
        #   set evaluation movefilter 4 2 0 4 0.08
        #   set evaluation movefilter 4 3 -1 0 0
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
        cl_eq, cl_plies, win_probs = _parse_cubeless(output)
        log.info("gnubg: %d moves parsed, cube_action=%r", len(moves), cube)
        if not moves and not cube:
            log.warning("gnubg: no moves parsed — raw output:\n%s", output)

        return AnalysisResult(moves=moves, cube_action=cube,
                              cube_equities=cube_eqs,
                              cubeless_equity=cl_eq, cubeless_plies=cl_plies,
                              win_probs=win_probs,
                              raw_output=output)

    def rollout(self, gnubg_id: str, trials: int = 10368, timeout: int = 7200) -> AnalysisResult:
        """Roll out all hint candidates for a position via gnubg."""
        parts = gnubg_id.split(":")
        if len(parts) != 2:
            raise ValueError(f"Expected 'posid:matchid', got: {gnubg_id!r}")
        position_id, match_id = parts

        # Rollout quality settings live in ~/.gnubg/gnubgrc on the server:
        #   set threads 10
        #   set rollout trials 10368   (app overrides this per-job anyway)
        #   set rollout cubeful on
        #   set rollout varredn on
        #   set rollout quasirandom on
        #   set rollout cube-equal-chequer on
        #   set rollout truncation enable off
        #   set rollout bearofftruncation exact on
        #   set rollout bearofftruncation onesided on
        #   set rollout jsd stop on
        #   set rollout jsd minimumgames 144
        #   set rollout jsd limit 2.33

        commands = "\n".join([
            f"set rollout trials {trials}",
            f"set matchid {match_id}",
            f"set board {position_id}",
            "hint",
            "rollout",
            "quit",
        ]) + "\n"

        log.info("gnubg: starting rollout (%d trials) for %s", trials, gnubg_id)
        try:
            proc = subprocess.run(
                [self._path, "--tty"],
                input=commands,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError:
            raise RuntimeError(f"gnubg not found at {self._path!r}")
        except subprocess.TimeoutExpired:
            raise TimeoutError(f"gnubg rollout timed out after {timeout}s")

        output = proc.stdout + proc.stderr
        log.debug("gnubg rollout output:\n%s", output)
        # Dump raw output for format inspection — remove once rollout parsing is confirmed
        try:
            import tempfile, pathlib
            pathlib.Path("/tmp/gnubg_rollout_debug.txt").write_text(output)
        except Exception:
            pass

        all_moves = _parse_moves(output)
        # Rollout result lines carry a standard error "(0.003)" after the equity;
        # hint lines do not.  Prefer rollout results; fall back to hint if none found.
        rollout_moves = [m for m in all_moves if m.std_error > 0 or m.method == "Rollout"]
        log.info("gnubg rollout: %d total move lines parsed, %d with rollout SE",
                 len(all_moves), len(rollout_moves))
        moves = rollout_moves if rollout_moves else all_moves
        # _enrich_std_errors handles any format variant where SE isn't inline
        _enrich_std_errors(output, moves)

        cube = _parse_cube_action(output)
        cube_eqs = _parse_cube_equities(output)
        cl_eq, cl_plies, win_probs = _parse_cubeless(output)
        log.info("gnubg rollout: %d moves final, cube_action=%r", len(moves), cube)
        # A cube-decision position (no dice) legitimately has no chequer moves —
        # only cube analysis. Only warn when nothing at all came back.
        if not moves and not cube:
            log.warning("gnubg rollout: no moves parsed — raw output:\n%s", output)

        return AnalysisResult(
            moves=moves, cube_action=cube,
            cube_equities=cube_eqs,
            cubeless_equity=cl_eq, cubeless_plies=cl_plies,
            win_probs=win_probs,
            raw_output=output,
        )

    # kept for API compatibility
    def alive(self) -> bool:
        return True

    def close(self) -> None:
        pass

    def restart(self) -> None:
        pass


# ── Output parsing ────────────────────────────────────────────────────────────

# Matches hint lines like:
#   " 1. Eval           13/11 6/5                      Eq.: +0.156"
#   " 1. Cubeful 0-ply  8/5 6/5                        Eq.: +0.200"
# And rollout lines (no method label, SE in parens) like:
#   " 1.  13/11 6/5*                                   Eq.: +0.185 ( ± 0.003)"
# Group 4 captures the SE when present — its presence identifies rollout results.
# gnubg uses "±" (U+00B1) before the SE value; the pattern accepts it optionally.
_MOVE_RE = re.compile(
    r"^\s*(\d+)\.\s+(.+?)\s{2,}Eq\.:\s*([+-]?\d+\.\d+)"
    r"(?:\s+\(\s*[±+]?\s*(\d+\.\d+)\s*\))?",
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
    re.MULTILINE,  # ^ must match start of each line
)

# "4-ply cubeless equity +0.117"
_CUBELESS_RE = re.compile(
    r"(\d+)-ply cubeless equity\s+([+-]?\d+\.\d+)",
    re.IGNORECASE,
)
# "  0.514 0.242 0.021 - 0.486 0.172 0.002"  (W Wg Wbg - L Lg Lbg)
_WIN_PROBS_RE = re.compile(
    r"(\d+\.\d+)\s+(\d+\.\d+)\s+(\d+\.\d+)\s+-\s+(\d+\.\d+)\s+(\d+\.\d+)\s+(\d+\.\d+)"
)

# Within a move line, notation is everything after the method/ply label.
# "Cubeful 0-ply  8/5 6/5" → method="Cubeful 0-ply", notation="8/5 6/5"
# "Eval           13/11 6/5" → method="Eval", notation="13/11 6/5"
_METHOD_NOTATION_RE = re.compile(r'^((?:Cubeful\s+\S+-ply|\w+))\s+(.+)$')

# Rollout SE: " 1.  13/11 6/5  Eq.: +0.185 ( ± 0.003)"  — ± is U+00B1
_ROLLOUT_SE_RE = re.compile(
    r"^\s*(\d+)\.\s+.*?Eq\.:\s*[+-]?\d+\.\d+\s+\(\s*[±+]?\s*(\d+\.\d+)\s*\)",
    re.MULTILINE,
)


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

        std_error = float(m.group(4)) if m.group(4) else 0.0
        moves.append(Move(rank=rank, method=method, notation=notation,
                          equity=equity, probabilities=prob,
                          std_error=std_error))
    return moves


def _parse_cube_action(text: str) -> str:
    matches = _CUBE_RE.findall(text)
    return matches[-1].strip() if matches else ""


def _parse_cube_equities(text: str) -> list[CubeEquity]:
    sections = list(_CUBEFUL_SECTION_RE.finditer(text))
    if not sections:
        return []
    equities = []
    for lm in _CUBEFUL_LINE_RE.finditer(sections[-1].group(1)):
        equities.append(CubeEquity(
            rank=int(lm.group(1)),
            action=lm.group(2).strip(),
            equity=float(lm.group(3)),
        ))
    return equities


def _parse_cubeless(text: str) -> tuple[float | None, int, list[float]]:
    """Return (cubeless_equity, plies, [W, Wg, Wbg, L, Lg, Lbg]) or (None, 0, [])."""
    cms = list(_CUBELESS_RE.finditer(text))
    if not cms:
        return None, 0, []
    cm = cms[-1]
    plies = int(cm.group(1))
    equity = float(cm.group(2))
    # Win probs follow the cubeless equity line — find the last occurrence too
    pms = list(_WIN_PROBS_RE.finditer(text))
    probs = [float(pms[-1].group(i)) for i in range(1, 7)] if pms else []
    return equity, plies, probs
