#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
VERSION=11.0.1
SHA256=f976bec4351143b7219bf1ba65a72e9a1183d44cd44813b944723b6df49db92f
URL="https://www.swi-prolog.org/download/stable/src/swipl-$VERSION.tar.gz"
PREFIX=${SWIPL_PREFIX:-"$HOME/.local/swipl-$VERSION"}
BIN_LINK=${SWIPL_BIN_LINK:-"$HOME/.local/bin/swipl"}
ARCHIVE="$ROOT/work/swipl-$VERSION.tar.gz"
SOURCE="$ROOT/work/swipl-$VERSION"
BUILD="$ROOT/work/swipl-build"

mkdir -p "$ROOT/work"
if [ ! -f "$ARCHIVE" ]; then
    curl --fail --location --retry 3 --output "$ARCHIVE.download" "$URL"
    mv "$ARCHIVE.download" "$ARCHIVE"
fi

ACTUAL=$(shasum -a 256 "$ARCHIVE" | awk '{print $1}')
if [ "$ACTUAL" != "$SHA256" ]; then
    echo "SHA-256 mismatch for $ARCHIVE: expected $SHA256, got $ACTUAL" >&2
    exit 1
fi

if [ ! -f "$SOURCE/CMakeLists.txt" ]; then
    tar -xzf "$ARCHIVE" -C "$ROOT/work"
fi

cmake -S "$SOURCE" -B "$BUILD" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DSWIPL_PACKAGES=ON \
    '-DSWIPL_PACKAGE_LIST=json;http' \
    -DSWIPL_PACKAGES_GUI=OFF \
    -DSWIPL_PACKAGES_JAVA=OFF \
    -DSWIPL_PACKAGES_ODBC=OFF \
    -DSWIPL_PACKAGES_BDB=OFF \
    -DINSTALL_DOCUMENTATION=OFF \
    -DBUILD_TESTING=OFF
cmake --build "$BUILD" --parallel "${SWIPL_BUILD_JOBS:-8}"
cmake --install "$BUILD"

TARGET="$PREFIX/bin/swipl"
mkdir -p "$(dirname -- "$BIN_LINK")"
if [ -e "$BIN_LINK" ] && [ ! -L "$BIN_LINK" ]; then
    echo "Refusing to replace non-symlink $BIN_LINK" >&2
    exit 1
fi
ln -sfn "$TARGET" "$BIN_LINK"
"$BIN_LINK" --version
