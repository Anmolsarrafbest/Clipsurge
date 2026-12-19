#!/usr/bin/env bash
# Copyright (c) 2026 unlimitedera. All Rights Reserved.
# Clipsurge installer for macOS and Linux.
#   curl -fsSL https://raw.githubusercontent.com/unlimitedera/Clipsurge/main/install.sh | bash
# Options (environment): CLIPSURGE_DIR=<folder>  CLIPSURGE_CPU=1  CLIPSURGE_NOLAUNCH=1  CLIPSURGE_BRANCH=<name>
set -euo pipefail
REPO="unlimitedera/Clipsurge"
BRANCH="${CLIPSURGE_BRANCH:-main}"
OS="$(uname -s)"
if [ "$OS" = "Darwin" ]; then DEF="$HOME/Applications/Clipsurge"; else DEF="${XDG_DATA_HOME:-$HOME/.local/share}/clipsurge"; fi
DIR="${CLIPSURGE_DIR:-$DEF}"
step() { printf '\n\033[32m==> %s\033[0m\n' "$1"; }
info() { printf '    %s\n' "$1"; }
fail() { printf '\n\033[31mInstall stopped: %s\033[0m\nNothing is broken: run the same command again, or see docs/INSTALL.md.\n' "$1"; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

printf '\n\033[32mClipsurge installer\033[0m\nCopyright (c) 2026 unlimitedera. All Rights Reserved.\n'
echo "Free to install and use. See LICENSE."
echo "Install folder: $DIR"

# ---------- 1. Python 3.11 or 3.12 ----------
step "Checking Python"
PY=""
for c in python3.11 python3.12 python3; do
  if have "$c" && "$c" -c 'import sys; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,12) else 1)' 2>/dev/null; then PY="$(command -v "$c")"; break; fi
done
if [ -z "$PY" ]; then
  if [ "$OS" = "Darwin" ] && have brew; then info "Installing Python 3.11 with Homebrew"; brew install python@3.11 >/dev/null; PY="$(brew --prefix)/bin/python3.11"
  elif have apt-get; then info "Installing Python 3.11 (asks for your password)"; sudo apt-get update -qq && sudo apt-get install -y -qq python3.11 python3.11-venv >/dev/null || true; PY="$(command -v python3.11 || true)"
  elif have dnf; then sudo dnf install -y -q python3.11 >/dev/null || true; PY="$(command -v python3.11 || true)"
  fi
fi
if [ -z "$PY" ] || ! "$PY" -c 'import sys; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,12) else 1)' 2>/dev/null; then
  # newer systems ship only Python 3.13+: get a private Python 3.11 with uv (no password needed, kept inside your home folder)
  info "Getting Python 3.11 with uv (from astral.sh)"
  have uv || { curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh >/dev/null 2>&1 || true; }
  UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
  [ -x "$UV" ] && "$UV" python install 3.11 >/dev/null 2>&1 && PY="$("$UV" python find 3.11 2>/dev/null || true)"
fi
[ -n "$PY" ] || fail "Python 3.11 or 3.12 is needed. Install Python 3.11 and run this again."
info "Using $("$PY" --version) at $PY"
if [ "$OS" = "Linux" ] && ! "$PY" -c 'import venv, ensurepip' 2>/dev/null; then
  have apt-get && { info "Adding the Python venv module (asks for your password)"; sudo apt-get install -y -qq "python3.$("$PY" -c 'import sys;print(sys.version_info[1])')-venv" >/dev/null || true; }
fi

# ---------- 2. Clipsurge files ----------
step "Downloading Clipsurge"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
curl -fsSL "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" -o "$TMP/src.tgz" || fail "Could not download Clipsurge from GitHub."
tar -xzf "$TMP/src.tgz" -C "$TMP"
SRC="$(find "$TMP" -maxdepth 1 -type d -name 'Clipsurge-*' | head -1)"
mkdir -p "$DIR"
# your videos, settings and keys stay: data, secrets, .venv and tools are never touched
( cd "$SRC" && tar --exclude=./data --exclude=./secrets --exclude=./.venv --exclude=./tools -cf - . ) | ( cd "$DIR" && tar -xf - )
info "Files are in $DIR"

# ---------- 3. ffmpeg ----------
step "Checking ffmpeg"
if have ffmpeg && have ffprobe; then info "ffmpeg found"
elif [ "$OS" = "Darwin" ] && have brew; then info "Installing ffmpeg with Homebrew"; brew install ffmpeg >/dev/null
elif have apt-get; then info "Installing ffmpeg (asks for your password)"; sudo apt-get install -y -qq ffmpeg >/dev/null
elif have dnf; then sudo dnf install -y -q ffmpeg >/dev/null || fail "Install ffmpeg (it may need RPM Fusion) and run this again."
elif have pacman; then sudo pacman -S --noconfirm ffmpeg >/dev/null
else fail "Install ffmpeg with your package manager and run this again."; fi
have ffmpeg || fail "ffmpeg is still missing."
# Homebrew's plain ffmpeg has no caption support (libass). Clipsurge needs it, so get the full build.
FILTERS="$(ffmpeg -hide_banner -filters 2>/dev/null || true)"     # read it whole: an early-exiting grep breaks the pipe under pipefail
if ! printf '%s\n' "$FILTERS" | awk '{print $2}' | grep -x ass >/dev/null; then
  if [ "$OS" = "Darwin" ] && have brew; then
    info "Your ffmpeg cannot add captions. Installing ffmpeg-full with Homebrew (Clipsurge uses it, your ffmpeg stays)"
    brew install ffmpeg-full >/dev/null || fail "Could not install ffmpeg-full. Run: brew install ffmpeg-full"
  else
    info "Warning: your ffmpeg cannot add captions (no libass). Install a full ffmpeg from your package manager."
  fi
fi

# ---------- 4. Python environment ----------
step "Setting up Python packages (a few minutes)"
[ -x "$DIR/.venv/bin/python" ] || "$PY" -m venv "$DIR/.venv" || fail "Could not create the Python environment."
VPY="$DIR/.venv/bin/python"
"$VPY" -m pip install --upgrade pip --quiet --disable-pip-version-check
info "Installing the main packages"
"$VPY" -m pip install -r "$DIR/dependencies/requirements.txt" -c "$DIR/dependencies/constraints.txt" --quiet --disable-pip-version-check || fail "Package install failed. Run it again, or see docs/INSTALL.md."
info "Installing the on-screen text reader"
"$VPY" -m pip install -r "$DIR/dependencies/requirements-ocr.txt" -c "$DIR/dependencies/constraints.txt" --no-deps --quiet --disable-pip-version-check || info "The on-screen text reader could not be installed. Gaming mode still works without it."
info "Installing lip reading (for cut to the speaker)"
"$VPY" -m pip install -r "$DIR/dependencies/requirements-lips.txt" -c "$DIR/dependencies/constraints.txt" --no-deps --quiet --disable-pip-version-check || info "Lip reading could not be installed. Cut to the speaker will use voices and movement."
if [ "$OS" = "Linux" ] && [ -z "${CLIPSURGE_CPU:-}" ] && have nvidia-smi; then
  info "NVIDIA graphics card found. Installing GPU speech libraries (large download)"
  "$VPY" -m pip install -r "$DIR/dependencies/requirements-gpu.txt" -c "$DIR/dependencies/constraints.txt" --quiet --disable-pip-version-check || info "GPU libraries failed. Speech to text will use the processor."
else info "Speech to text will run on the processor."; fi

# ---------- 5. Check it starts ----------
step "Checking the install"
( cd "$DIR" && "$VPY" -c "import clipsurge.server, cv2, faster_whisper, yt_dlp; print('ok')" ) | tail -1 | grep -qx ok || fail "Clipsurge did not load. Please open a GitHub issue with the text above."
info "Everything loads"
chmod +x "$DIR/start.sh"

# ---------- 6. Launcher ----------
if [ "$OS" = "Linux" ] && [ -d "$HOME/.local/share/applications" -o -d "$HOME/.local/share" ]; then
  mkdir -p "$HOME/.local/share/applications"
  cat > "$HOME/.local/share/applications/clipsurge.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Clipsurge
Comment=Long videos in, captioned clips out
Exec=$DIR/start.sh
Icon=$DIR/web/apple-touch-icon.png
Terminal=true
Categories=AudioVideo;Video;
EOF
  info "Added Clipsurge to your app menu"
elif [ "$OS" = "Darwin" ]; then
  mkdir -p "$HOME/Applications"
  printf '#!/bin/bash\n"%s/start.sh"\n' "$DIR" > "$HOME/Applications/Clipsurge.command"; chmod +x "$HOME/Applications/Clipsurge.command"
  info "Start it from ~/Applications/Clipsurge.command"
fi

printf '\n\033[32mClipsurge is installed.\033[0m\nStart it any time with: %s/start.sh\nIt opens at http://127.0.0.1:8420  (only this computer can reach it).\n' "$DIR"
[ -n "${CLIPSURGE_NOLAUNCH:-}" ] || exec "$DIR/start.sh"
