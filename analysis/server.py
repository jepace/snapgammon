"""Standalone gnubg analysis server.

Listens on a local TCP port, accepts JSON requests, returns move analysis.
Run this as a persistent service alongside the Streamlit app.

Usage:
    python analysis/server.py [--port 8502] [--gnubg /usr/local/bin/gnubg] [--plies 2]

API:
    POST /analyze
    Body:  {"gnubg_id": "<posid>:<matchid>", "plies": 2}
    Reply: {"moves": [{"rank":1, "notation":"13/11 6/5", "equity":0.156, "method":"Eval"}, ...],
            "cube_action": ""}

    GET  /health
    Reply: {"status": "ok", "gnubg_alive": true}
"""

import argparse
import json
import logging
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

# Allow running directly from this file's directory
sys.path.insert(0, str(Path(__file__).parent.parent))

from analysis.gnubg_engine import GnubgEngine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

_engine: GnubgEngine | None = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # suppress per-request access log
        pass

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(body))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {"status": "ok", "gnubg_alive": _engine.alive()})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/analyze":
            self._send_json(404, {"error": "not found"})
            return

        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length))
        except json.JSONDecodeError:
            self._send_json(400, {"error": "invalid JSON"})
            return

        gnubg_id = body.get("gnubg_id", "").strip()
        if not gnubg_id:
            self._send_json(400, {"error": "gnubg_id required"})
            return

        plies = int(body.get("plies", 2))

        try:
            log.info("Analyzing %s (plies=%d)", gnubg_id, plies)
            result = _engine.analyze(gnubg_id, plies=plies)
            self._send_json(200, {
                "moves": [
                    {
                        "rank": m.rank,
                        "notation": m.notation,
                        "equity": m.equity,
                        "method": m.method,
                        "probabilities": m.probabilities,
                    }
                    for m in result.moves
                ],
                "cube_action": result.cube_action,
            })
            log.info("→ %d moves found", len(result.moves))
        except Exception as exc:
            log.exception("Analysis failed")
            self._send_json(500, {"error": str(exc)})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port",   type=int,   default=8080)
    parser.add_argument("--host",   default="127.0.0.1")
    parser.add_argument("--gnubg",  default="gnubg", help="path to gnubg binary")
    parser.add_argument("--plies",  type=int,   default=2)
    args = parser.parse_args()

    global _engine
    log.info("Starting gnubg engine (%s)…", args.gnubg)
    _engine = GnubgEngine(gnubg_path=args.gnubg, default_plies=args.plies)
    log.info("gnubg ready")

    server = HTTPServer((args.host, args.port), Handler)
    log.info("Analysis server listening on %s:%d", args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _engine.close()
        log.info("Stopped")


if __name__ == "__main__":
    main()
