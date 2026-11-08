#!/usr/bin/env bash
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="${CLAUDE_SKILLS_DIR:-$HOME/.claude/skills}/overseas-securities-tax"

if [[ ! -f "$SRC/SKILL.md" ]]; then
  echo "SKILL.md not found in $SRC" >&2
  exit 1
fi

mkdir -p "$DEST"
for item in SKILL.md requirements.txt assets references scripts; do
  if [[ -e "$SRC/$item" ]]; then
    cp -R "$SRC/$item" "$DEST/"
  fi
done
find "$DEST" -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
find "$DEST" -name '*.pyc' -delete 2>/dev/null || true

echo "Installed to: $DEST"
echo "Next: restart Claude Code or start a new session, then ask for 境外所得/报税/年末筹划."
