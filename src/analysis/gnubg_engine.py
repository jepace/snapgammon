"""gnubg Python-mode wrapper.

Uses gnubg's built-in Python interpreter (gnubg -p) so analysis results
arrive as structured JSON rather than terminal text that needs regex parsing.

gnubg -p runs a Python script inside gnubg's embedded interpreter; the
gnubg module exposes hint(), evaluate(), etc. which return Python dicts.

Rollout note: gnubg's 'rollout' command in non-GUI mode runs internally
but discards results (they go to the ncurses display, not stdout).  The
Python API also doesn't expose rollout results after command("rollout").
deep_eval() therefore runs a high-ply cubeful evaluation instead, which
is accurate enough for most positions and fast.
"""

import json
import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

_SENTINEL = "<<<GNUBG_RESULT>>>"

# Script template run inside gnubg -p.  Positional format args filled in by
# Python, NOT by gnubg — gnubg never sees the { } placeholders.
_HINT_SCRIPT = """\
import gnubg, json, sys
gnubg.command('set evaluation chequerplay evaluation plies {plies}')
gnubg.command('set evaluation cubedecision evaluation plies {plies}')
gnubg.command('set matchid {match_id}')
gnubg.command('set board {position_id}')
_h = gnubg.hint()
sys.stdout.write('{sentinel}' + json.dumps(_h))
sys.stdout.flush()
"""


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


class GnubgEngine:
    def __init__(self, gnubg_path: str = "gnubg", default_plies: int = 2):
        self._path = gnubg_path
        self._default_plies = default_plies

    # ── internal ──────────────────────────────────────────────────────────────

    def _run_script(self, script: str, timeout: int = 120) -> dict:
        """Write script to a temp file, run gnubg -p on it, return parsed JSON."""
        fd, path = tempfile.mkstemp(suffix=".py", prefix="snapgammon_gnubg_")
        try:
            os.close(fd)
            with open(path, "w") as f:
                f.write(script)
            try:
                proc = subprocess.run(
                    [self._path, "-p", path],
                    capture_output=True, text=True, timeout=timeout,
                )
            except FileNotFoundError:
                raise RuntimeError(f"gnubg not found at {self._path!r}")
            except subprocess.TimeoutExpired:
                raise TimeoutError(f"gnubg timed out after {timeout}s")

            raw = proc.stdout
            log.debug("gnubg raw output length: %d", len(raw))
            idx = raw.find(_SENTINEL)
            if idx == -1:
                log.warning("gnubg: result sentinel missing; stdout[:500]=%r", raw[:500])
                return {}
            return json.loads(raw[idx + len(_SENTINEL):])
        finally:
            if os.path.exists(path):
                os.unlink(path)

    # ── public API ────────────────────────────────────────────────────────────

    def analyze(self, gnubg_id: str, plies: int | None = None) -> AnalysisResult:
        """Analyze a position given a '<position_id>:<match_id>' string."""
        parts = gnubg_id.split(":")
        if len(parts) != 2:
            raise ValueError(f"Expected 'posid:matchid', got: {gnubg_id!r}")
        position_id, match_id = parts
        plies = plies if plies is not None else self._default_plies

        script = _HINT_SCRIPT.format(
            plies=plies,
            match_id=match_id,
            position_id=position_id,
            sentinel=_SENTINEL,
        )

        log.info("gnubg: analyzing %s at %d plies", gnubg_id, plies)
        data = self._run_script(script, timeout=120)
        if not data:
            log.warning("gnubg: empty result for %s", gnubg_id)
            return AnalysisResult()

        result = _hint_to_result(data)
        log.info("gnubg: %d moves, cube_action=%r", len(result.moves), result.cube_action)
        if not result.moves and not result.cube_action:
            log.warning("gnubg: no moves or cube action for %s", gnubg_id)
        return result

    def rollout(self, gnubg_id: str, trials: int = 10368, timeout: int = 7200) -> AnalysisResult:
        """Deep 4-ply cubeful evaluation (gnubg rollout output is inaccessible in -p mode).

        gnubg's rollout command runs internally but discards results to the ncurses
        display.  We run a high-ply evaluation instead, which is accurate and fast.
        """
        parts = gnubg_id.split(":")
        if len(parts) != 2:
            raise ValueError(f"Expected 'posid:matchid', got: {gnubg_id!r}")
        position_id, match_id = parts

        script = _HINT_SCRIPT.format(
            plies=4,
            match_id=match_id,
            position_id=position_id,
            sentinel=_SENTINEL,
        )

        log.info("gnubg: deep 4-ply eval (rollout substitute) for %s", gnubg_id)
        data = self._run_script(script, timeout=300)
        if not data:
            log.warning("gnubg: empty deep-eval result for %s", gnubg_id)
            return AnalysisResult()

        result = _hint_to_result(data, method_label="4-ply")
        log.info("gnubg: deep eval %d moves, cube_action=%r", len(result.moves), result.cube_action)
        if not result.moves and not result.cube_action:
            log.warning("gnubg: no results from deep eval for %s", gnubg_id)
        return result

    # kept for API compatibility
    def alive(self) -> bool:
        return True

    def close(self) -> None:
        pass

    def restart(self) -> None:
        pass


# ── Conversion from gnubg.hint() JSON to AnalysisResult ──────────────────────

def _probs_str(probs: list[float]) -> str:
    """Format [W, Wg, Wbg, Lg, Lbg] → '0.301 0.057 0.002 - 0.699 0.382 0.007'."""
    if len(probs) < 5:
        return ""
    w, wg, wbg, lg, lbg = probs[0], probs[1], probs[2], probs[3], probs[4]
    l = 1.0 - w
    return f"{w:.3f} {wg:.3f} {wbg:.3f} - {l:.3f} {lg:.3f} {lbg:.3f}"


def _hint_to_result(data: dict, method_label: str = "") -> AnalysisResult:
    """Convert the dict returned by gnubg.hint() into an AnalysisResult."""
    hint_type = data.get("hinttype", "chequer")
    hints = data.get("hint", [])

    if hint_type == "chequer":
        moves = []
        win_probs: list[float] = []
        plies = 0

        for h in hints:
            rank = h.get("movenum", 0)
            notation = h.get("move", "")
            equity = h.get("equity", 0.0)
            ctx = h.get("context", {})
            details = h.get("details", {})
            probs = details.get("probs", [])  # [W, Wg, Wbg, Lg, Lbg]

            if not plies:
                plies = ctx.get("plies", 0)

            method = method_label or h.get("type", "eval")
            std_error = float(details.get("stderr", 0.0))

            if rank == 1 and len(probs) >= 5:
                w = probs[0]
                win_probs = [w, probs[1], probs[2], 1.0 - w, probs[3], probs[4]]

            moves.append(Move(
                rank=rank, notation=notation, equity=equity,
                method=method, probabilities=_probs_str(probs),
                std_error=std_error,
            ))

        return AnalysisResult(
            moves=moves,
            win_probs=win_probs,
            cubeless_plies=plies,
        )

    elif hint_type == "cube":
        # Cube decision: gnubg returns cube action recommendations
        cube_equities = []
        cube_action = ""
        for h in hints:
            rank = h.get("rank", h.get("movenum", len(cube_equities) + 1))
            action = h.get("action", h.get("move", ""))
            equity = h.get("equity", 0.0)
            cube_equities.append(CubeEquity(rank=rank, action=action, equity=equity))
        if cube_equities:
            cube_action = cube_equities[0].action
        return AnalysisResult(cube_action=cube_action, cube_equities=cube_equities)

    log.warning("gnubg: unknown hinttype %r", hint_type)
    return AnalysisResult()
