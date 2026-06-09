"""Persistent gnubg subprocess wrapper.

gnubg is run in TTY mode (--tty) and kept alive across calls to avoid
startup overhead.  Communication is plain stdin/stdout — gnubg emits a
state prompt after every command, which we use as a synchronisation marker.
The prompt is always "(state) " e.g. "(No game) ", "(Moving) ", "(Cube action) ".

gnubg command notes (tested against gnubg 1.06 / FreeBSD pkg):
  set board <14-char position-id>   — load checker positions
  set matchid <12-char match-id>    — load match state (cube, scores, dice, turn)
  hint                               — list best moves for current position/dice
  set evaluation plies <n>          — depth: 0=1-ply, 2=2-ply (fast), 3=expensive
  quit                               — exit

If your gnubg version uses different command names, update CMD_* constants below.
"""

import logging
import re
import queue
import subprocess
import threading
import time
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


CMD_SET_BOARD   = "set board {position_id}"
CMD_SET_MATCH   = "set matchid {match_id}"
CMD_SET_PLIES   = "set evaluation plies {plies}"
CMD_HINT        = "hint"
CMD_QUIT        = "quit"

# gnubg prompt is always "(state) " — never a fixed string.
# e.g. "(No game) ", "(Moving) ", "(Cube action) "
# Two cases:
#   1. Command with output: multi-line text ending with the prompt — has "\n"
#   2. Silent command: gnubg emits only the bare prompt, no newline before it
_PROMPT_SUFFIX   = ") "
# Match any "(word) " style prompt — case-insensitive, any chars inside parens
_BARE_PROMPT_RE  = re.compile(r'^\([^)]+\) $')  # whole buffer is just a prompt


@dataclass
class Move:
    rank: int
    notation: str
    equity: float
    method: str = ""       # "Eval" or "Rollout"
    probabilities: str = ""  # raw win/loss/gammon string if present


@dataclass
class AnalysisResult:
    moves: list[Move] = field(default_factory=list)
    cube_action: str = ""  # e.g. "Double, take" if it's a cube decision
    raw_output: str = ""


class GnubgEngine:
    """Persistent gnubg process.  Thread-safe for single-caller use."""

    def __init__(self, gnubg_path: str = "gnubg", default_plies: int = 2):
        self._path = gnubg_path
        self._default_plies = default_plies
        self._proc: subprocess.Popen | None = None
        self._q: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._start()

    # ── Lifecycle ────────────────────────────────────────────────────────────

    def _start(self) -> None:
        self._proc = subprocess.Popen(
            [self._path, "--tty"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,  # merge — gnubg writes its prompt to stderr
            text=True,
            bufsize=0,
        )
        t = threading.Thread(target=self._reader, daemon=True)
        t.start()
        # Drain ALL startup output. gnubg emits multiple chunks (board + banner
        # + prompt) so we loop until the queue is quiet for 2 seconds.
        # Poke with a newline first in case this build needs input to emit a prompt.
        self._proc.stdin.write("\n")
        self._proc.stdin.flush()
        chunks = []
        while True:
            try:
                chunk = self._q.get(timeout=2)
                chunks.append(chunk)
            except queue.Empty:
                break
        log.info("gnubg startup consumed %d chunk(s)", len(chunks))

    def _reader(self) -> None:
        """Background thread: read stdout char-by-char, push chunks at prompts."""
        buf = ""
        while True:
            ch = self._proc.stdout.read(1)
            if not ch:
                log.warning("gnubg reader: EOF — process ended")
                self._q.put(None)  # EOF / process died
                return
            buf += ch
            if buf.endswith(_PROMPT_SUFFIX):
                has_nl = "\n" in buf
                bare_match = bool(_BARE_PROMPT_RE.match(buf))
                log.debug(
                    "gnubg reader: ends with ') ', len=%d has_nl=%s bare=%s buf=%r",
                    len(buf), has_nl, bare_match, buf[-80:],
                )
                if has_nl or bare_match:
                    log.debug("gnubg reader: emitting chunk len=%d", len(buf))
                    self._q.put(buf)
                    buf = ""

    def _drain(self, timeout: float = 60) -> str:
        try:
            chunk = self._q.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError(f"gnubg did not respond within {timeout}s")
        if chunk is None:
            raise RuntimeError("gnubg process ended unexpectedly")
        return chunk

    def _cmd(self, command: str, timeout: float = 60) -> str:
        log.info("gnubg << %s", command)
        self._proc.stdin.write(command + "\n")
        self._proc.stdin.flush()
        result = self._drain(timeout=timeout)
        log.info("gnubg >> %s", result.replace("\n", "\\n"))
        return result

    def restart(self) -> None:
        try:
            self.close()
        except Exception:
            pass
        self._start()

    def close(self) -> None:
        try:
            self._cmd(CMD_QUIT, timeout=5)
        except Exception:
            pass
        try:
            self._proc.terminate()
            self._proc.wait(timeout=3)
        except Exception:
            pass

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    # ── Analysis ─────────────────────────────────────────────────────────────

    def analyze(
        self,
        gnubg_id: str,
        plies: int | None = None,
    ) -> AnalysisResult:
        """Analyze a position given a '<position_id>:<match_id>' string.

        Returns an AnalysisResult with ranked moves and equities.
        Restarts gnubg automatically if the process has died.
        """
        if not self.alive():
            self.restart()

        plies = plies if plies is not None else self._default_plies

        try:
            parts = gnubg_id.split(":")
            if len(parts) != 2:
                raise ValueError(f"Expected 'posid:matchid', got: {gnubg_id!r}")
            position_id, match_id = parts
        except ValueError:
            raise

        with self._lock:
            try:
                self._cmd(CMD_SET_PLIES.format(plies=plies))
                self._cmd(CMD_SET_MATCH.format(match_id=match_id))
                self._cmd(CMD_SET_BOARD.format(position_id=position_id))
                raw = self._cmd(CMD_HINT, timeout=120)
            except Exception:
                # Engine is in an unknown state — restart it for next call
                try:
                    self.restart()
                except Exception:
                    pass
                raise

        return AnalysisResult(
            moves=_parse_moves(raw),
            cube_action=_parse_cube_action(raw),
            raw_output=raw,
        )


# ── Output parsing ────────────────────────────────────────────────────────────

# Matches lines like:
#   " 1. Eval           13/11 6/5                      Eq.: +0.156"
#   " 2. Rollout        24/20 13/10                    Eq.: -0.023"
_MOVE_RE = re.compile(
    r"^\s*(\d+)\.\s+(\w+)\s+(.+?)\s{2,}Eq\.:\s*([+-]?\d+\.\d+)",
    re.MULTILINE,
)

# Probability line that sometimes follows:
#   "    0.547 0.147 0.004 - 0.453 0.101 0.002"
_PROB_RE = re.compile(
    r"^\s+([\d. -]+(?:CL|MWC)?)",
    re.MULTILINE,
)

# Cube action output:
#   "Correct cube action: Double, take"
_CUBE_RE = re.compile(r"Correct cube action:\s*(.+)", re.IGNORECASE)


def _parse_moves(text: str) -> list[Move]:
    moves = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = _MOVE_RE.match(line)
        if not m:
            continue
        prob = ""
        if i + 1 < len(lines):
            pm = _PROB_RE.match(lines[i + 1])
            if pm:
                prob = pm.group(1).strip()
        moves.append(
            Move(
                rank=int(m.group(1)),
                method=m.group(2),
                notation=m.group(3).strip(),
                equity=float(m.group(4)),
                probabilities=prob,
            )
        )
    return moves


def _parse_cube_action(text: str) -> str:
    m = _CUBE_RE.search(text)
    return m.group(1).strip() if m else ""
