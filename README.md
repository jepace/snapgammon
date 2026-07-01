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
    gnubg_engine.py          Wraps `gnubg -p` (embedded Python) for analysis
  templates/                 index, edit, saved, login
  static/                    board.js, favicon
tools/
  eval_accuracy.py           Accuracy harness for labeled board photos
deploy.sh                    rsync deploy into a FreeBSD bastille jail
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

Analysis requires the `gnubg` binary, run in Python mode (`gnubg -p`). On Debian
it installs to `/usr/games/gnubg` (not on `PATH`), so set `analysis.gnubg_path`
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
| GET      | `/saved`, `/history`     | Saved positions.                              |
| POST     | `/analyze-image`         | Upload a photo; starts a vision job.          |
| POST     | `/new-manual`            | Start a blank position (no photo).            |
| GET      | `/job/<job_id>`          | Job status (polled by the UI).                |
| POST     | `/job/<job_id>/result`   | Save confirmed/corrected board.               |
| POST     | `/job/<job_id>/analysis` | Run gnubg analysis on the saved position.     |
| DELETE   | `/job/<job_id>`          | Delete a job.                                 |
| GET      | `/job/<job_id>/image`    | Fetch the (warped) board image.               |
| POST     | `/decode-id`             | Decode an XGID / GNU BG ID into a board.      |
| POST     | `/generate-ids`          | Encode a board into XGID + GNU BG IDs.        |
| GET      | `/healthz`               | Health check.                                 |
| GET/POST | `/login`, `/logout`      | Auth (only active if `password` is set).      |

## Architecture notes

- **Single process, multi-threaded** (waitress). Job state (`_jobs`) lives in
  memory and is shared across threads but **not** across processes — run one
  process with multiple threads. Horizontal scaling would need shared state
  (e.g. Redis). Jobs are LRU-capped in memory and pruned on disk.
- **gnubg is stateless per call**: each analysis writes a temp script and runs
  `gnubg -p`. A semaphore caps concurrent subprocesses so a burst can't
  fork-bomb the host. A sentinel string isolates the JSON result from gnubg's
  banner output.
- **Board convention** (`board[0..25]`): index 0 = on-roll player's bar,
  1–24 = points (positive = on-roll player, negative = opponent), 25 =
  opponent's bar. "Player" always means the player on roll.

## Evaluating vision accuracy

```sh
python tools/eval_accuracy.py eval/            # score labeled photos
python tools/eval_accuracy.py eval/ --verbose  # per-point errors
```

`eval/NNN.jpg` paired with `eval/NNN.json` (same schema the vision model
returns). See the tool's docstring for details.

## Deploying

`deploy.sh` rsyncs the repo into a FreeBSD bastille jail at
`/usr/local/bastille/jails/snapgammon/root/var/www/snapgammon`, excluding
`.git`, `config.json`, `data/`, and build artifacts. Run as root from the repo
root. Adapt the paths for other environments.

### FreeBSD / rc.d (auto-start in a jail)

`rc.d/snapgammon` runs the app under `daemon(8)` as an unprivileged
`snapgammon` user, with a pidfile under `/var/run/snapgammon` and stdout/stderr
forwarded to syslog (tag `snapgammon`). Config knobs are `rc.conf` variables
(`snapgammon_user`, `snapgammon_dir`, `snapgammon_data`, `snapgammon_port`,
`snapgammon_threads`, `snapgammon_envfile`) — see the script header for
defaults.

**One-time setup**, run as root **inside the jail**:

```sh
# 1. Runtime deps (adjust the python version to what's available)
pkg install -y python311 gnubg

# 2. Dedicated, unprivileged service user
pw groupadd snapgammon
pw useradd snapgammon -g snapgammon -c "Snapgammon service" \
    -d /nonexistent -s /usr/sbin/nologin

# 3. Deploy the app (from the repo, on your workstation/build host)
#    ./deploy.sh   →  populates /var/www/snapgammon in the jail

# 4. Python venv (persists across deploys — deploy.sh excludes .venv/)
python3.11 -m venv /var/www/snapgammon/.venv
/var/www/snapgammon/.venv/bin/pip install -r /var/www/snapgammon/requirements.txt
chown -R root:wheel /var/www/snapgammon/.venv   # read-only to the service user

# 5. config.json — copy the sample, fill in API keys, restrict to the service user
cp /var/www/snapgammon/config.json.sample /var/www/snapgammon/config.json
$EDITOR /var/www/snapgammon/config.json
chown snapgammon:snapgammon /var/www/snapgammon/config.json
chmod 640 /var/www/snapgammon/config.json

# 6. Datastore — kept outside the webroot so a redeploy can never touch it
mkdir -p /var/db/snapgammon/data
chown -R snapgammon:snapgammon /var/db/snapgammon
chmod 750 /var/db/snapgammon /var/db/snapgammon/data

# 7. FLASK_SECRET — generate once, keep it out of rc.conf/process args
mkdir -p /usr/local/etc/snapgammon
( umask 077; printf 'FLASK_SECRET=%s\n' "$(openssl rand -hex 32)" \
    > /usr/local/etc/snapgammon/env )
chown root:wheel /usr/local/etc/snapgammon/env
chmod 600 /usr/local/etc/snapgammon/env

# 8. Install the rc script
install -o root -g wheel -m 555 rc.d/snapgammon /usr/local/etc/rc.d/snapgammon

# 9. syslog — route the "snapgammon" tag to its own logfile
cat >> /etc/syslog.conf <<'EOF'

!snapgammon
*.*                                             /var/log/snapgammon.log
!*
EOF
touch /var/log/snapgammon.log
service syslogd restart

# 10. newsyslog — rotate it
echo '/var/log/snapgammon.log               root:wheel     644  7     *    @T00  ZC' \
    >> /etc/newsyslog.conf

# 11. Enable + start
sysrc snapgammon_enable="YES"
service snapgammon start
service snapgammon status
```

Notes:
- If this jail forwards syslog to the host (e.g. a shared `/var/run/log`
  socket) instead of running its own `syslogd`, apply steps 9–10 on the host
  instead of in the jail.
- `SNAPGAMMON_DATA`, `PORT`, `THREADS`, and `FLASK_SECRET` are all read from
  the process environment (`src/app.py`) — the rc script sets the first three
  from its `snapgammon_*` variables and sources the rest from
  `snapgammon_envfile`, so no code changes were needed to support this.
- After the one-time setup, redeploys are just `./deploy.sh` (code only —
  `config.json`, `data/`, and `.venv/` are all excluded) followed by
  `service snapgammon restart`.
- `opencv-python-headless` isn't installable via pip on FreeBSD; if you want
  the auto-warp feature, `pkg install py311-opencv` into the venv's
  site-packages instead, or install it as a system pip inside the venv with
  `--system-site-packages` when creating it.
