#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

PKG="$STAGE/overseas-securities-tax"
mkdir -p "$PKG"
cp "$ROOT/SKILL.md" "$ROOT/requirements.txt" "$PKG/"
cp -R "$ROOT/assets" "$ROOT/references" "$ROOT/scripts" "$PKG/"
find "$PKG" -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
find "$PKG" -name '*.pyc' -delete 2>/dev/null || true

mkdir -p "$ROOT/dist"
rm -f "$ROOT/dist/overseas-securities-tax.zip"
(cd "$STAGE" && zip -qr "$ROOT/dist/overseas-securities-tax.zip" overseas-securities-tax)

echo "Built: $ROOT/dist/overseas-securities-tax.zip"
unzip -l "$ROOT/dist/overseas-securities-tax.zip" | tail -5
