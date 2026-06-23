"""gnubg Python-mode wrapper.

Uses gnubg's built-in Python interpreter (gnubg -p) so analysis results
arrive as structured JSON rather than terminal text that needs regex parsing.

gnubg -p runs a Python script inside gnubg's embedded interpreter; the
gnubg module exposes hint(), evaluate(), etc. which return Python dicts.

Two analysis paths, chosen automatically:
- Move (chequer) decisions — dice rolled: gnubg.hint() returns ranked moves
  with per-move win/gammon/backgammon probabilities.
- Cube decisions — no dice: gnubg.hint() raises ("not yet implemented"), so we
  fall back to gnubg.evaluate() (cubeless win probs + equity) and
  gnubg.cfevaluate() (no-double / double-take / double-pass equities and the
  recommended cube action).
"""

import json
import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

_SENTINEL = "<<<GNUBG_RESULT>>>"

# Script template run inside gnubg -p.  Named format args are filled in by
# Python, NOT by gnubg — gnubg never sees the placeholders.  Literal braces in
# the script body are doubled so str.format leaves them intact.
_ANALYZE_SCRIPT = """\
import gnubg, json, sys
gnubg.command('set evaluation chequerplay evaluation plies {plies}')
gnubg.command('set evaluation cubedecision evaluation plies {plies}')
gnubg.command('set matchid {match_id}')
gnubg.command('set board {position_id}')
try:
    _payload = {{"kind": "chequer", "hint": gnubg.hint()}}
except Exception:
    # gnubg.hint() raises for cube decisions; the cube evaluators work without dice.
    _payload = {{
        "kind": "cube",
        "evaluate": list(gnubg.evaluate()),
        "cfevaluate": list(gnubg.cfevaluate()),
        "plies": {plies},
    }}
sys.stdout.write('{sentinel}' + json.dumps(_payload))
sys.stdout.flush()
"""


@dataclass
class Move:
    rank: int
    notation: str
    equity: float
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
    cube_optimal_equity: float | None = None  # cf[0]: gnubg's optimal cubeful equity
    cubeless_equity: float | None = None
    cubeless_plies: int = 0
    win_probs: list[float] = field(default_factory=list)  # W Wg Wbg L Lg Lbg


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

        script = _ANALYZE_SCRIPT.format(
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

        result = _payload_to_result(data)
        log.info("gnubg: %d moves, cube_action=%r", len(result.moves), result.cube_action)
        if not result.moves and not result.cube_action:
            log.warning("gnubg: no moves or cube action for %s", gnubg_id)
        return result


# ── Conversion from gnubg.hint() JSON to AnalysisResult ──────────────────────

def _probs_str(probs: list[float]) -> str:
    """Format [W, Wg, Wbg, Lg, Lbg] → '0.301 0.057 0.002 - 0.699 0.382 0.007'."""
    if len(probs) < 5:
        return ""
    w, wg, wbg, lg, lbg = probs[0], probs[1], probs[2], probs[3], probs[4]
    l = 1.0 - w
    return f"{w:.3f} {wg:.3f} {wbg:.3f} - {l:.3f} {lg:.3f} {lbg:.3f}"


def _payload_to_result(data: dict) -> AnalysisResult:
    """Dispatch the script payload to the matching converter."""
    kind = data.get("kind")
    if kind == "chequer":
        return _chequer_to_result(data.get("hint") or {})
    if kind == "cube":
        return _cube_to_result(
            data.get("evaluate") or [],
            data.get("cfevaluate") or [],
            int(data.get("plies", 0)),
        )
    log.warning("gnubg: unknown payload kind %r", kind)
    return AnalysisResult()


def _chequer_to_result(hint: dict) -> AnalysisResult:
    """Convert a gnubg.hint() chequer dict into ranked moves + win probs."""
    moves = []
    win_probs: list[float] = []
    plies = 0

    for h in hint.get("hint", []):
        rank = h.get("movenum", 0)
        equity = h.get("equity", 0.0)
        ctx = h.get("context", {})
        probs = (h.get("details") or {}).get("probs", [])  # [W, Wg, Wbg, Lg, Lbg]

        if not plies:
            plies = ctx.get("plies", 0)

        if rank == 1 and len(probs) >= 5:
            w = probs[0]
            win_probs = [w, probs[1], probs[2], 1.0 - w, probs[3], probs[4]]

        moves.append(Move(
            rank=rank, notation=h.get("move", ""), equity=equity,
            probabilities=_probs_str(probs),
        ))

    return AnalysisResult(moves=moves, win_probs=win_probs, cubeless_plies=plies)


def _cube_to_result(ev: list[float], cf: list[float], plies: int) -> AnalysisResult:
    """Convert gnubg.evaluate()/cfevaluate() output into a cube-decision result.

    ev = [P(win), P(winG), P(winBG), P(loseG), P(loseBG), cubeless_equity]
    cf = [optimal, nodouble, take, drop, recommendation_int, recommendation_text]
         (all cubeful money equities from the on-roll player's perspective)
    """
    win_probs: list[float] = []
    cubeless_equity = None
    if len(ev) >= 6:
        w = ev[0]
        win_probs = [w, ev[1], ev[2], 1.0 - w, ev[3], ev[4]]
        cubeless_equity = ev[5]

    cube_action = ""
    cube_equities: list[CubeEquity] = []
    cube_optimal_equity = None
    if len(cf) >= 6:
        cube_optimal_equity = cf[0]
        cube_action = str(cf[5])
        cube_equities = [
            CubeEquity(rank=1, action="No double", equity=cf[1]),
            CubeEquity(rank=2, action="Double, take", equity=cf[2]),
            CubeEquity(rank=3, action="Double, pass", equity=cf[3]),
        ]

    return AnalysisResult(
        cube_action=cube_action,
        cube_equities=cube_equities,
        cube_optimal_equity=cube_optimal_equity,
        cubeless_equity=cubeless_equity,
        cubeless_plies=plies,
        win_probs=win_probs,
    )
