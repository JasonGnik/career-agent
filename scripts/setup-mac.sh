#!/usr/bin/env bash
# Compatible with macOS Bash 3.2. The install and launch steps also run on Linux.
set -euo pipefail
umask 077
unset CAREER_ALLOW_SUBMIT CAREER_ALLOW_LIVE

fail() {
    echo "$*" >&2
    exit 1
}

usage="Usage: $0 [--profile name] [private.careerprofile | --export file.careerprofile]"
name=personal
export CAREER_ACCOUNTS_DIR="${CAREER_ACCOUNTS_DIR:-$HOME/.career-agent/accounts}"
[[ $CAREER_ACCOUNTS_DIR = /* ]] || fail "Use an absolute accounts path."
if [[ ${1-} = --profile ]]; then
    [[ ${2-} =~ ^[a-z0-9][a-z0-9_-]{0,63}$ ]] || fail "Use 1–64 lowercase letters, numbers, hyphens or underscores. Start with a letter or number."
    name=$2
    shift 2
fi
mode=start
if [[ ${1-} = --export ]]; then
    [[ $# -eq 2 && -n $2 ]] || fail "$usage"
    mode='export'
    shift
fi
[[ $# -le 1 ]] || fail "$usage"
archive=${1-}
if [[ $# -eq 1 ]]; then
    if [[ $mode = start ]]; then
        [[ -f "$archive" && -r "$archive" ]] || fail "Choose a readable profile file."
    fi
    [[ "$archive" = /* ]] || archive="$PWD/$archive"
fi
cd "$(dirname "$0")/.."
if [[ $mode = export ]]; then
    cd backend
    exec uv run --locked --python 3.12 python -m career_agent.accounts export "$name" "$archive"
fi

unset CAREER_CONFIG_ENV_ONLY COMPOSIO_API_KEY COMPOSIO_GMAIL_AUTH_CONFIG_ID COMPOSIO_USER_ID
unset CAREER_WORKDAY_LINK_FILE CAREER_SECURITY_CODE_FILE
export CAREER_ISOLATED_PROFILE=1

node_ready() {
    command -v npm >/dev/null && command -v node >/dev/null &&
        node -e 'const [major, minor] = process.versions.node.split(".").map(Number);
            process.exit(major > 20 || (major === 20 && minor >= 9) ? 0 : 1)'
}

# macOS only. Keep an older system Node installation untouched.
if [[ $(uname -s) = Darwin ]] && { ! command -v uv >/dev/null || ! node_ready; }; then
    command -v brew >/dev/null || fail "Install Homebrew from https://brew.sh and follow its PATH instructions."
    command -v uv >/dev/null || brew install uv
    if ! node_ready; then
        brew install node@22
        prefix=$(brew --prefix node@22)
        PATH="$prefix/bin:$PATH"
    fi
fi
command -v uv >/dev/null || fail "Install uv."
node_ready || fail "Install Node 20.9+ with npm."

export UV_PYTHON=3.12
web_port=${CAREER_WEB_PORT:-3000}
api_port=${CAREER_API_PORT:-8000}
(
    cd backend
    uv sync --locked
    uv run --locked python - "$web_port" "$api_port" <<'PY'
import socket
import sys

web, api = map(int, sys.argv[1:])
if web == api or not all(1 <= port <= 65535 for port in (web, api)):
    sys.exit('Choose two distinct ports between 1 and 65535.')
for port in (web, api):
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind(('127.0.0.1', port))
            listener.listen()
        except OSError as error:
            sys.exit(f'Cannot use port {port}: {error}')
PY
    uv run --locked playwright install chromium
)
(
    cd web
    npm ci
    npx --no-install playwright install chromium
)

if [[ -n "$archive" ]]; then
    (
        cd backend
        uv run --locked python -m career_agent.accounts import "$name" "$archive"
    )
fi

exec backend/.venv/bin/python scripts/dev.py --accounts --web-port "$web_port" --api-port "$api_port"
