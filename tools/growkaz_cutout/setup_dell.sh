#!/usr/bin/env bash
# Set up the Cutout Tales renderer on the Dell (Ubuntu). Safe to re-run. Works with or without sudo.
#   With passwordless/interactive sudo: installs the cairo dev packages with apt.
#   Without sudo: downloads the same .deb files, unpacks them under ~/cairo-sdk and builds pycairo against them.
set -euo pipefail
cd "$(dirname "$0")"
SDK="$HOME/cairo-sdk"; PCDIR="$SDK/root/usr/lib/x86_64-linux-gnu/pkgconfig"

if pkg-config --exists cairo 2>/dev/null; then
  echo "System cairo headers found."
elif sudo -n true 2>/dev/null; then
  sudo apt-get update -qq && sudo apt-get install -y libcairo2-dev pkg-config python3-dev ffmpeg
else
  echo "No sudo: unpacking cairo headers into $SDK"
  mkdir -p "$SDK/dl" && cd "$SDK/dl"
  apt-get download libcairo2-dev libxcb1-dev libxcb-render0-dev libxcb-shm0-dev libxrender-dev libxext-dev libx11-dev \
    x11proto-dev libpixman-1-dev libfreetype-dev libfontconfig-dev libxau-dev libxdmcp-dev >/dev/null
  for d in *.deb; do dpkg -x "$d" "$SDK/root"; done
  ln -sf /usr/lib/x86_64-linux-gnu/libcairo.so.2 "$SDK/root/usr/lib/x86_64-linux-gnu/libcairo.so"
  # point cairo.pc at the unpacked prefix and drop its Requires (pycairo only needs cairo.h and libcairo)
  sed -i "s|^prefix=.*|prefix=$SDK/root/usr|; s|^libdir=.*|libdir=\${prefix}/lib/x86_64-linux-gnu|; s|^includedir=.*|includedir=\${prefix}/include|; /^Requires/d" "$PCDIR/cairo.pc"
  cd - >/dev/null
  export PKG_CONFIG_PATH="$PCDIR"
  export CFLAGS="-I$SDK/root/usr/include -I$SDK/root/usr/include/freetype2 -I$SDK/root/usr/include/pixman-1"
fi

python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
[ -s "$HOME/kokoro-models/kokoro-v1.0.onnx" ] || echo "NOTE: Kokoro model files missing in ~/kokoro-models (see requirements.txt)."
.venv/bin/python run.py doctor
