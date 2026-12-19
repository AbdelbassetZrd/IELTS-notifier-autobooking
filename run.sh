#!/usr/bin/env bash
# Start the IELTS notifier on Linux or macOS: FastAPI backend (port 8000) + React dashboard (port 5173).
# First run checks Python / Node / Chrome and installs the Python and npm packages
# (again automatically whenever requirements.txt or package.json change). Ctrl+C stops both.
# Works with macOS's old bash 3.2.
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
OS="$(uname -s)"
VENV="$ROOT/backend/.venv"

say()  { printf '\033[1m▶ %s\033[0m\n' "$*"; }
fail() { printf '\033[31m✖ %s\033[0m\n' "$*"; exit 1; }
ask()  { local a; read -r -p "$1 [y/N] " a </dev/tty || true; [ "$a" = y ] || [ "$a" = Y ]; }

# ---------- 1. tools: Python 3.9+, Node 18+, Google Chrome ----------
install_hint() {   # $1 = what (python|node|chrome)
  if [ "$OS" = Darwin ]; then
    if command -v brew >/dev/null; then
      case "$1" in
        python) ask "Install Python with Homebrew now?" && brew install python && return 0 ;;
        node)   ask "Install Node.js with Homebrew now?" && brew install node && return 0 ;;
        chrome) ask "Install Google Chrome with Homebrew now?" && brew install --cask google-chrome && return 0 ;;
      esac
    fi
    case "$1" in
      python) fail "Python 3.9+ is needed: install it from https://www.python.org/downloads/macos/ then run ./run.sh again" ;;
      node)   fail "Node.js 18+ is needed: install the LTS from https://nodejs.org then run ./run.sh again" ;;
      chrome) fail "Google Chrome is needed: install it from https://www.google.com/chrome/ then run ./run.sh again" ;;
    esac
  else
    case "$1" in
      python) fail "Python 3.9+ is needed:  sudo apt install python3 python3-venv   (or your distro's package)" ;;
      node)   fail "Node.js 18+ is needed:  https://nodejs.org  (or: sudo apt install nodejs npm)" ;;
      chrome) fail "Google Chrome is needed: https://www.google.com/chrome/" ;;
    esac
  fi
}

PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3.9 python3; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then PY="$c"; break; fi
done
if [ -z "$PY" ] && [ ! -x "$VENV/bin/python" ]; then install_hint python; PY=python3; fi

if ! command -v node >/dev/null || ! node -e 'process.exit(+process.versions.node.split(".")[0] < 18 ? 1 : 0)' 2>/dev/null; then
  install_hint node
fi

if [ "$OS" = Darwin ]; then
  [ -d "/Applications/Google Chrome.app" ] || [ -d "$HOME/Applications/Google Chrome.app" ] || install_hint chrome
else
  command -v google-chrome >/dev/null || command -v google-chrome-stable >/dev/null || command -v chromium >/dev/null \
    || command -v chromium-browser >/dev/null || install_hint chrome
fi

# ---------- 2. packages (first run, or when the requirement files change) ----------
hash_of() { cksum "$1" | cut -d' ' -f1; }

if [ ! -x "$VENV/bin/python" ]; then
  say "Creating the Python environment (backend/.venv)…"
  "$PY" -m venv "$VENV" || fail "Could not create the venv (Debian/Ubuntu: sudo apt install python3-venv)"
fi
REQ_HASH="$(hash_of "$ROOT/backend/requirements.txt")"
if [ "$(cat "$VENV/.installed" 2>/dev/null)" != "$REQ_HASH" ]; then
  say "Installing the Python packages…"
  "$VENV/bin/python" -m pip install -q --upgrade pip
  "$VENV/bin/python" -m pip install -q -r "$ROOT/backend/requirements.txt"
  echo "$REQ_HASH" > "$VENV/.installed"
fi

PKG_HASH="$(hash_of "$ROOT/frontend/package.json")"
if [ ! -d "$ROOT/frontend/node_modules" ] || [ "$(cat "$ROOT/frontend/node_modules/.installed" 2>/dev/null)" != "$PKG_HASH" ]; then
  say "Installing the dashboard packages (npm)…"
  (cd "$ROOT/frontend" && npm install --no-audit --no-fund)
  echo "$PKG_HASH" > "$ROOT/frontend/node_modules/.installed"
fi

# ---------- 3. start ----------
BACK=""; FRONT=""
cleanup() { trap - EXIT INT TERM; [ -n "$BACK" ] && kill "$BACK" 2>/dev/null; [ -n "$FRONT" ] && kill "$FRONT" 2>/dev/null; wait 2>/dev/null; exit 0; }
trap cleanup EXIT INT TERM

(cd "$ROOT/backend" && exec "$VENV/bin/python" -m uvicorn app.main:app --host 127.0.0.1 --port 8000) &
BACK=$!
(cd "$ROOT/frontend" && exec ./node_modules/.bin/vite --host 127.0.0.1 --port 5173 --strictPort) &
FRONT=$!

sleep 3
echo ""
echo "  ✅ IELTS notifier running →  http://localhost:5173"
echo "     (API docs: http://127.0.0.1:8000/docs)   Ctrl+C to stop."
echo ""
if [ -z "$NO_BROWSER" ]; then
  if [ "$OS" = Darwin ]; then open http://localhost:5173 >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null; then xdg-open http://localhost:5173 >/dev/null 2>&1 || true; fi
fi

# stop everything as soon as one of the two exits (no `wait -n`: macOS bash 3.2 lacks it)
while kill -0 "$BACK" 2>/dev/null && kill -0 "$FRONT" 2>/dev/null; do sleep 1; done
echo "One part stopped — shutting down."
