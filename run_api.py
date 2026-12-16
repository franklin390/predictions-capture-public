#!/usr/bin/env python3
"""Serve the read-only API + dashboard (roadmap step 5).

    python run_api.py                 # http://127.0.0.1:8000
    python run_api.py --port 9000
    API_KEY=secret python run_api.py  # require X-API-Key on /api/* requests

Uses the stdlib wsgiref server — fine for the low volume this tool runs at
(docs/project-context.md: don't over-build for scale that doesn't exist). For higher load,
point a real WSGI server at `capture.api.app:make_app()` instead, e.g.:
    waitress-serve --call capture.api.app:make_app
"""
from __future__ import annotations

import argparse
import logging
from wsgiref.simple_server import make_server

from capture.api.app import make_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("run_api")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    app = make_app()
    with make_server(args.host, args.port, app) as httpd:
        logger.info("serving on http://%s:%d  (Ctrl-C to stop)", args.host, args.port)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            logger.info("shutting down")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
