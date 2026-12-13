#!/usr/bin/env bash
set -euo pipefail

# Build native macOS PeekPixel.app and drag-to-Applications .dmg installer
PYTHON_BIN="${PYTHON_BIN:-python3}"
ARCH="$(uname -m)"
DMG_NAME="PeekPixel-macOS-${ARCH}.dmg"

echo "Generating macOS .icns and assets..."
"$PYTHON_BIN" -m peekpixel.icon_gen

echo "Building PeekPixel.app via PyInstaller..."
"$PYTHON_BIN" -m PyInstaller --noconfirm --clean PeekPixel_macOS.spec

echo "Ad-hoc signing PeekPixel.app..."
codesign --force --deep --sign - "dist/PeekPixel.app" || true

echo "Creating drag-to-Applications DMG: dist/${DMG_NAME}"
STAGE_DIR="build/dmg_stage"
rm -rf "$STAGE_DIR" "dist/${DMG_NAME}"
mkdir -p "$STAGE_DIR"
cp -R "dist/PeekPixel.app" "$STAGE_DIR/PeekPixel.app"
ln -s /Applications "$STAGE_DIR/Applications"

hdiutil create \
  -volname "PeekPixel" \
  -srcfolder "$STAGE_DIR" \
  -ov \
  -format UDZO \
  "dist/${DMG_NAME}"

rm -rf "$STAGE_DIR"
echo "Done! macOS installer ready at: dist/${DMG_NAME}"
