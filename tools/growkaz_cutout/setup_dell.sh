#!/usr/bin/env bash
# One-time setup of the Cutout Tales renderer on the Dell (Ubuntu). Safe to re-run.
# Needs sudo once, for the system cairo headers that pycairo builds against.
set -euo pipefail
cd "$(dirname "$0")"

if ! pkg-config --exists cairo; then
  echo "Installing system packages (sudo): libcairo2-dev pkg-config python3-dev ffmpeg fonts-poppins"
  sudo apt-get update -qq
  sudo apt-get install -y libcairo2-dev pkg-config python3-dev ffmpeg
  sudo apt-get install -y fonts-poppins || echo "fonts-poppins not available; text will use a fallback sans (set GROWKAZ_FONT)."
fi

python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
.venv/bin/python run.py doctor
