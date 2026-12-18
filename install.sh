#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
chmod +x "$DIR/run.sh" "$DIR/launcher.py" "$DIR/pretty/pdf_reader.py" "$DIR/efficient/pdf_reader.py"

APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS_DIR"
DESKTOP="$APPS_DIR/pdfreader.desktop"

cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=PDFReader
Comment=Fast, modern PDF reader for English study with dual windows, temporary ink, pronunciation, and AI tutor
Exec=$DIR/run.sh %F
Icon=$DIR/icon.svg
Terminal=false
Categories=Office;Viewer;
MimeType=application/pdf;
StartupWMClass=dev.local.PDFReader.launcher
EOF

chmod +x "$DESKTOP"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" 2>/dev/null || true

echo "Installed PDFReader desktop entry -> $DESKTOP"
echo "You can now launch 'PDFReader' from your applications menu or run: $DIR/run.sh"
