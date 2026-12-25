#!/usr/bin/env bash
set -eu
unset DISPLAY WAYLAND_DISPLAY
exec xvfb-run -a -s '-screen 0 1440x1000x24' bash -c '
  set -eu
  xfwm4 --compositor=off >/dev/null 2>&1 &
  wm=$!
  trap "kill $wm 2>/dev/null || true" EXIT
  sleep 0.5
  kill -0 "$wm"
  python3 "$@"
' bash "$(dirname "$0")/run.py" "$@"
