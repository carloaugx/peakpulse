#!/usr/bin/env bash
set -euo pipefail

# Build a self-contained PeakPulse Flatpak bundle (.flatpak) using uv + flatpak
# Runtime: org.gnome.Platform//51 (Python 3.14, GTK 3, WebKit2GTK 4.1, libsecret)

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PKG_DIR="$ROOT_DIR/packaging/flatpak"
APP_ID="io.github.carloaugx.PeakPulse"
RUNTIME="org.gnome.Platform"
RUNTIME_VER="51"
ARCH="$(uname -m)"
VERSION="$(python3 -c 'import tomllib, pathlib; print(tomllib.loads(pathlib.Path("'"$ROOT_DIR"'/pyproject.toml").read_text())["project"]["version"])')"

BUILD_ROOT="$(mktemp -d -t peakpulse-flatpak-XXXXXX)"
trap 'rm -rf "$BUILD_ROOT"' EXIT

APP_DIR="$BUILD_ROOT/app-build"
REPO_DIR="$BUILD_ROOT/repo"
DIST_DIR="$ROOT_DIR/dist"
BUNDLE_PATH="$DIST_DIR/peakpulse-${VERSION}-${ARCH}.flatpak"

mkdir -p "$DIST_DIR"

echo "==> Initializing Flatpak build directory ($APP_ID v$VERSION, runtime $RUNTIME//$RUNTIME_VER)..."
flatpak build-init "$APP_DIR" "$APP_ID" "$RUNTIME" "$RUNTIME" "$RUNTIME_VER"

SITE_PACKAGES="$APP_DIR/files/lib/python3.14/site-packages"
mkdir -p \
  "$SITE_PACKAGES" \
  "$APP_DIR/files/bin" \
  "$APP_DIR/files/share/applications" \
  "$APP_DIR/files/share/metainfo" \
  "$APP_DIR/files/share/licenses/${APP_ID}" \
  "$APP_DIR/files/share/icons/hicolor/scalable/apps" \
  "$APP_DIR/files/share/icons/hicolor/512x512/apps"

echo "==> Installing PeakPulse and Python dependencies into Flatpak /app (Python 3.14)..."
uv pip install \
  --python-version 3.14 \
  --python-platform x86_64-unknown-linux-gnu \
  --target "$SITE_PACKAGES" \
  --no-deps \
  "$ROOT_DIR"

# Install runtime dependencies from pyproject.toml (manylinux wheels + pure python)
DEPS=$(python3 -c 'import tomllib, pathlib; print("\n".join(tomllib.loads(pathlib.Path("'"$ROOT_DIR"'/pyproject.toml").read_text())["project"]["dependencies"]))')
echo "$DEPS" > "$BUILD_ROOT/requirements.txt"

uv pip install \
  --python-version 3.14 \
  --python-platform x86_64-unknown-linux-gnu \
  --target "$SITE_PACKAGES" \
  -r "$BUILD_ROOT/requirements.txt"

# Remove build-only / test / cache bloat from site-packages to keep bundle lean and fast
find "$SITE_PACKAGES" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find "$SITE_PACKAGES" -type d -name "tests" -path "*/pyarrow/*" -exec rm -rf {} + 2>/dev/null || true

echo "==> Installing launcher, desktop entry, AppStream metadata, and icons..."
cat > "$APP_DIR/files/bin/peakpulse-desktop" <<'EOF'
#!/bin/sh
export PYTHONPATH="/app/lib/python3.14/site-packages${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m peakpulse.cli ui "$@"
EOF
chmod 0755 "$APP_DIR/files/bin/peakpulse-desktop"

cat > "$APP_DIR/files/bin/peakpulse" <<'EOF'
#!/bin/sh
export PYTHONPATH="/app/lib/python3.14/site-packages${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m peakpulse.cli "$@"
EOF
chmod 0755 "$APP_DIR/files/bin/peakpulse"

install -m 0644 "$PKG_DIR/${APP_ID}.desktop" "$APP_DIR/files/share/applications/${APP_ID}.desktop"
install -m 0644 "$PKG_DIR/${APP_ID}.metainfo.xml" "$APP_DIR/files/share/metainfo/${APP_ID}.metainfo.xml"
install -m 0644 "$ROOT_DIR/LICENSE" "$APP_DIR/files/share/licenses/${APP_ID}/LICENSE"
install -m 0644 "$ROOT_DIR/assets/icon.svg" "$APP_DIR/files/share/icons/hicolor/scalable/apps/${APP_ID}.svg"
uv run --offline python3 -c '
from PIL import Image
img = Image.open("'"$ROOT_DIR"'/assets/icon.png").convert("RGBA")
img = img.resize((512, 512), Image.Resampling.LANCZOS)
img.save("'"$APP_DIR"'/files/share/icons/hicolor/512x512/apps/'"${APP_ID}"'.png", "PNG")
'

echo "==> Validating and composing AppStream catalog metadata (for Bazaar / GNOME Software / flatpak list)..."
appstreamcli validate --no-net "$PKG_DIR/${APP_ID}.metainfo.xml"
appstreamcli compose \
  --no-net \
  --prefix=/ \
  --origin=flatpak \
  --image-format=png \
  --components="${APP_ID}" \
  --result-root="$APP_DIR/files" \
  --data-dir="$APP_DIR/files/share/app-info/xmls" \
  --icons-dir="$APP_DIR/files/share/app-info/icons" \
  "$APP_DIR/files"
# Standardize output filename to <APP_ID>.xml.gz (appstreamcli names it after --origin=flatpak.xml.gz)
if [ -f "$APP_DIR/files/share/app-info/xmls/flatpak.xml.gz" ] && [ ! -f "$APP_DIR/files/share/app-info/xmls/${APP_ID}.xml.gz" ]; then
  mv "$APP_DIR/files/share/app-info/xmls/flatpak.xml.gz" "$APP_DIR/files/share/app-info/xmls/${APP_ID}.xml.gz"
fi

echo "==> Finalizing Flatpak sandbox permissions..."
flatpak build-finish "$APP_DIR" \
  --command=peakpulse-desktop \
  --share=ipc \
  --share=network \
  --socket=wayland \
  --socket=fallback-x11 \
  --device=dri \
  --talk-name=org.freedesktop.secrets \
  --env=PYTHONPATH=/app/lib/python3.14/site-packages

echo "==> Exporting OSTree repository and creating self-contained .flatpak bundle..."
flatpak build-export "$REPO_DIR" "$APP_DIR" stable
flatpak build-update-repo "$REPO_DIR"
flatpak build-bundle "$REPO_DIR" "$BUNDLE_PATH" "$APP_ID" stable \
  --runtime-repo=https://flathub.org/repo/flathub.flatpakrepo

ls -lh "$BUNDLE_PATH"
echo "==> Done! Install with:"
echo "    flatpak install --user \"$BUNDLE_PATH\""
echo "==> Run with:"
echo "    flatpak run $APP_ID"
