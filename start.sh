#!/usr/bin/env bash
# Copyright (c) 2026 unlimitedera. All Rights Reserved.
# Start Clipsurge on macOS or Linux and open it in the browser.
cd "$(dirname "$0")"
PORT="${CLIPSURGE_PORT:-8420}"
( sleep 4; if command -v open >/dev/null 2>&1; then open "http://127.0.0.1:$PORT"; elif command -v xdg-open >/dev/null 2>&1; then xdg-open "http://127.0.0.1:$PORT" >/dev/null 2>&1; fi ) &
exec ./.venv/bin/python -m clipsurge.server
