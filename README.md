# Snapgammon

Snap a photo of a backgammon board, get the position read by a vision model, fix
any mistakes, and analyze it with [GNU Backgammon](https://www.gnu.org/software/gnubg/).

The app turns a board photo into a canonical position (XGID + GNU BG IDs) and,
optionally, runs gnubg to get the best move or cube decision with win
probabilities.

## How it works

```
photo ──► board_detector ──► vision provider ──► board JSON ──► you confirm/fix
          (optional warp)     (Gemini/Claude)    (15+15 check)        │
                                                                      ▼
                                              XGID / GNU BG IDs ◄── xgid.py + gnubg_id.py
                                                                      │
                                                                      ▼
                                                          gnubg analysis (optional)
```

1. **Upload** a board photo (`/analyze-image`). If OpenCV is installed, the
   image is perspective-warped to a clean top-down rectangle first
   (`vision/board_detector.py`); otherwise the original is sent as-is.
2. **Read** the board with the configured vision provider
   (`vision/board_analyzer.py`). The prompt enforces the structural laws of
   backgammon (each side has exactly 15 checkers, one color per point) and an
   authoritative point-numbering protocol. Results are auto-rechecked.
3. **Confirm/correct** the position in the editor (`/edit/<job_id>`). The board
   is encoded to an XGID and GNU BG Position/Match IDs, which round-trip
   cleanly.
4. **Analyze** with gnubg (`/job/<job_id>/analysis`) if enabled. Two paths are
   chosen automatically:
   - **Move (chequer) decisions** — dice rolled: ranked moves with per-move
     win/gammon/backgammon probabilities.
   - **Cube decisions** — no dice: cubeless win probabilities + equity and the
     recommended cube action (no double / double-take / double-pass equities).

## Layout

```
src/
  app.py                     Flask app: routes, job state, auth, rate limiting
  config.py                  Loads config.json; builds the active provider
  xgid.py                    Board ⇄ XGID encoding; board flip
  gnubg_id.py                Board ⇄ GNU BG Position/Match ID encoding
  vision/
    board_detector.py        OpenCV board detection + perspective warp (optional)
    board_analyzer.py        Provider-agnostic prompt, JSON parse, validation
    providers/
      base.py                BoardAnalyzerProvider ABC
      anthropic_provider.py  Claude vision
      gemini_provider.py     Gemini vision
  analysis/
    base.py                  Engine-neutral contract: AnalysisEngine ABC + result types
    gnubg_engine.py          Pipes commands to `gnubg --tty -q` (text mode) for analysis
  templates/                 index, edit, saved, login
  static/                    board.js, favicon
tools/
  eval_accuracy.py           Accuracy harness for labeled board photos
rc.d/snapgammon               FreeBSD rc.d service script (see Deploying below)
deploy.sh                    Places app files into a FreeBSD bastille jail
                              (code, service user, datastore, secrets, logging)
```

## Setup

Requires Python 3.11+.

```sh
pip install -r requirements.txt
cp config.json.sample config.json   # then edit config.json (see below)
python src/app.py                   # serves on :8080 (waitress)
```

`config.json` is **gitignored** — your API keys never get committed.

### Configuration (`config.json`)

| Key                   | Meaning                                                        |
| --------------------- | -------------------------------------------------------------- |
| `provider`            | Active vision provider: `gemini` or `anthropic`.               |
| `anthropic.api_key`   | Claude API key (required if provider is `anthropic`).          |
| `anthropic.model`     | e.g. `claude-opus-4-8`.                                         |
| `gemini.api_key`      | Gemini API key (required if provider is `gemini`).             |
| `gemini.model`        | e.g. `gemini-2.5-pro`.                                          |
| `analysis.enabled`    | Enable gnubg analysis in the editor.                           |
| `analysis.engine`     | Which analysis engine to use (currently only `gnubg`).         |
| `analysis.plies`      | gnubg search depth 0–4 (default 4; gnubg's static evaluation maximum). |
| `analysis.gnubg_path` | Path to the `gnubg` binary (e.g. `/usr/games/gnubg`).          |
| `password` (optional) | If set, the whole app is gated behind a single-password login. |

Only the active provider's key is strictly required. To A/B test providers,
fill in both keys and flip `provider` (or use `tools/eval_accuracy.py`).

**Model choice matters more than speed.** For board reading, prefer the
strongest model (`gemini-2.5-pro` or `claude-opus-4-8`) over the Flash/Haiku
variants — they count checkers and follow the orientation protocol far more
reliably. gnubg analysis (move/cube quality) is independent of the vision model.

### gnubg

Analysis requires the `gnubg` binary, driven in **text mode**
(`gnubg --tty -q`, commands piped over stdin) — gnubg's embedded Python API
(`gnubg -p`) ignores the requested ply setting and returns stale cached
results, so `gnubg_engine.py` deliberately avoids it. On Debian gnubg
installs to `/usr/games/gnubg` (not on `PATH`), so set `analysis.gnubg_path`
accordingly. If `analysis.enabled` is false or the binary is missing, the app
still reads and encodes positions — only the analysis step is skipped.

### OpenCV (optional)

`opencv-python-headless` enables automatic board detection and perspective
correction. Without it, photos are sent to the vision model un-warped, which
still works but is less robust to camera angle.

## Environment variables

| Variable                          | Default | Purpose                                  |
| --------------------------------- | ------- | ---------------------------------------- |
| `PORT`                            | 8080    | Listen port.                             |
| `THREADS`                         | 8       | waitress worker threads.                 |
| `FLASK_SECRET`                    | random  | Session signing key (set in production). |
| `SNAPGAMMON_DATA`                 | `data/` | Job/meta storage directory.              |
| `SNAPGAMMON_MAX_UPLOAD_MB`        | 25      | Max upload size.                         |
| `SNAPGAMMON_MAX_JOBS_MEM`         | 500     | In-memory job cap (LRU-evicted).         |
| `SNAPGAMMON_MAX_JOB_DIRS`         | 2000    | On-disk job-dir cap (oldest pruned).     |
| `SNAPGAMMON_MAX_AI_ATTEMPTS`      | 20      | Vision retry budget per job.             |
| `SNAPGAMMON_GNUBG_CONCURRENCY`    | 2       | Max concurrent gnubg subprocesses.       |
| `SNAPGAMMON_GNUBG_WAIT`           | 30      | Seconds to wait for a gnubg slot.        |
| `SNAPGAMMON_RATE_LIMIT_REQUESTS`  | 10      | Per-IP requests per window.              |
| `SNAPGAMMON_RATE_LIMIT_WINDOW`    | 60      | Rate-limit window (seconds).             |

## HTTP routes

| Method   | Path                     | Purpose                                       |
| -------- | ------------------------ | --------------------------------------------- |
| GET      | `/`                      | Upload page.                                  |
| GET      | `/edit/<job_id>`         | Position editor.                              |
| GET      | `/saved`, `/history`     | Saved positions — recent + folders home view, or `?tags=` for a folder. |
| POST     | `/analyze-image`         | Upload a photo; starts a vision job.          |
| POST     | `/new-manual`            | Start a blank position (no photo).            |
| GET      | `/job/<job_id>`          | Job status (polled by the UI).                |
| POST     | `/job/<job_id>/result`   | Save confirmed/corrected board (and tags).    |
| POST     | `/job/<job_id>/tags`     | Update just a saved position's tags/folders.  |
| POST     | `/job/<job_id>/analysis` | Run gnubg analysis on the saved position.     |
| DELETE   | `/job/<job_id>`          | Delete a job.                                 |
| GET      | `/job/<job_id>/image`    | Fetch the (warped) board image.               |
| POST     | `/decode-id`             | Decode an XGID / GNU BG ID into a board.      |
| POST     | `/generate-ids`          | Encode a board into XGID + GNU BG IDs.        |
| GET      | `/healthz`               | Health check.                                 |
| GET/POST | `/login`, `/logout`      | Auth (only active if `password` is set).      |

### Tags / folders

Saved positions can carry multiple tags (e.g. `501`, `backgame`, `hard`),
editable from both the editor and the saved list. `/saved` shows the 25 most
recent positions plus a folder list (one row per tag, with counts); clicking
a folder filters to `/saved?tags=<tag>` across *all* saved positions, not
just the recent ones. Tags are sanitized server-side: trimmed, deduped
case-insensitively, capped at 12 tags per position and 30 characters each.

## Architecture notes

- **Single process, multi-threaded** (waitress). Job state (`_jobs`) lives in
  memory and is shared across threads but **not** across processes — run one
  process with multiple threads. Horizontal scaling would need shared state
  (e.g. Redis). Jobs are LRU-capped in memory and pruned on disk.
- **gnubg is stateless per call**: each analysis pipes a fresh set of commands
  over stdin to `gnubg --tty -q` and regex-parses the text output (ranked
  moves, or a cube-analysis block — chosen automatically based on whether
  dice were rolled). A semaphore caps concurrent subprocesses so a burst
  can't fork-bomb the host.
- **Board convention** (`board[0..25]`): index 0 = on-roll player's bar,
  1–24 = points (positive = on-roll player, negative = opponent), 25 =
  opponent's bar. "Player" always means the player on roll.

### Adding another analysis engine

`analysis/base.py` defines the whole contract: an `AnalysisEngine` takes the
canonical position (26-element board + match dict) and returns an
`AnalysisResult`. Everything downstream — colours, equity diffs, move arrows,
the saved `analysis` blob — depends only on that result type, never on which
engine produced it. Encoding the position into whatever format an engine wants
is the engine's own job; `GnubgEngine` builds its Position/Match ID pair
internally, while a library-based engine can take the board array directly.

To add one: subclass `AnalysisEngine`, implement `name` and `analyze()`, then
register it in `make_engine()` in `config.py` and add it to
`ANALYSIS_ENGINES`. Select it with `analysis.engine` in `config.json`. The
import happens inside `make_engine()`, so an engine whose dependency isn't
installed fails only when selected, rather than breaking startup.

## Evaluating vision accuracy

```sh
python tools/eval_accuracy.py eval/            # score labeled photos
python tools/eval_accuracy.py eval/ --verbose  # per-point errors
```

`eval/NNN.jpg` paired with `eval/NNN.json` (same schema the vision model
returns). See the tool's docstring for details.

## Deploying

`deploy.sh` places Snapgammon's files into a FreeBSD bastille jail at
`/usr/local/bastille/jails/snapgammon/root`, with the right ownership and
permissions. Run as root from the repo root, with the jail already created
and started (`bastille start snapgammon`). It's **pure file placement** — it
never runs anything inside the jail and never starts/restarts the service.
Safe to re-run any time; only touches what's missing or stale. Adapt the
paths at the top of the script for other environments.

What it does:

1. Syncs the app into `/var/www/snapgammon` (excludes `.git`, `config.json`,
   `data/`, `rc.d/`, and build artifacts, so those persist across deploys).
2. Installs `rc.d/snapgammon` to the jail's `/usr/local/etc/rc.d/`.
3. Creates the `snapgammon` user/group if missing, via `pw -R <jailroot>` —
   that edits the jail's own passwd/group files directly, no jail execution
   needed. The account gets a **real home directory** at
   `/var/db/snapgammon` (not `/nonexistent`) — `daemon(8)` sets `$HOME` from
   the passwd entry when it drops privilege, and gnubg reads/writes
   per-user state under `$HOME`; without a real one, gnubg analysis
   silently produced no output. `-s /usr/sbin/nologin` still blocks
   interactive login regardless. This step is idempotent, so re-running
   `deploy.sh` corrects the home dir on accounts created before this fix.
4. Creates the datastore at `/var/www/snapgammon/data` (alongside the app,
   where the code has always looked for it) — a **separate directory from
   the account's home dir above** — owned by that user. `deploy.sh`'s
   rsync already excludes `data/`, so a redeploy never touches it.
5. Copies `config.json.sample` → `config.json` **only if it doesn't already
   exist**, then locks it to the service user, mode `640`.
6. Generates `FLASK_SECRET` once into `/usr/local/etc/snapgammon/env`
   (`600 root:wheel`) if it isn't already there, so sessions survive
   restarts without the secret ever appearing in `rc.conf` or `ps`.
7. Touches `/var/log/snapgammon.log`, owned by the service user, mode
   `640`, and (re)writes its `newsyslog.conf` rotation entry to match.

**Logging**: `rc.d/snapgammon` runs the app under `daemon(8) -o
/var/log/snapgammon.log`, which appends the child's stdout/stderr straight
to that file — no `syslogd`/`syslog.conf` wiring needed. `daemon(8)` opens
that file *after* dropping privileges to the service user (`-u snapgammon`),
so it has to be owned/writable by that user, not root — `newsyslog` still
rotates it fine since root ignores file permissions. (An earlier version of
this script tried routing through `syslogd` via `daemon -s/-T`, but that
option's syslog-priority parsing turned out to be unreliable across FreeBSD
versions — a plain logfile is simpler and just works.)

**One-time setup** (and any time `requirements.txt`/packages change) —
install packages and start the service. This jail is already an isolated,
disposable environment, so there's no venv — Snapgammon runs straight
against the jail's system Python. Using [bastille](https://bastillebsd.org/)'s
own subcommands (no need to know `jexec`):

```sh
# Runtime deps, straight into the jail
bastille pkg snapgammon install -y python311 gnubg py311-pip

# App deps, straight into the jail's system site-packages
bastille cmd snapgammon pip-3.11 install -r /var/www/snapgammon/requirements.txt

# Enable + start the service
bastille sysrc snapgammon snapgammon_enable=YES
bastille service snapgammon snapgammon start
bastille service snapgammon snapgammon status
```

After that, a normal redeploy is just:

```sh
./deploy.sh
bastille service snapgammon snapgammon restart   # only if you want the new code live now
```

Notes:
- Flask's `TEMPLATES_AUTO_RELOAD` is on, so a `templates/*.html` or
  `static/*` change takes effect on the very next page load — no restart
  needed. Anything under `src/*.py` only loads once at process start, so
  those changes do need `service snapgammon restart`.
- `SNAPGAMMON_DATA`, `PORT`, `THREADS`, and `FLASK_SECRET` are all read from
  the process environment (`src/app.py`) — `rc.d/snapgammon` sets the first
  three from its `snapgammon_*` rc.conf variables and sources the rest from
  `snapgammon_envfile`, so no application code changes were needed.
- `opencv-python-headless` isn't installable via pip on FreeBSD; if you want
  the auto-warp feature, `bastille pkg snapgammon install -y py311-opencv`
  instead.
