#!/bin/sh
# Idempotent solver: applies the reference patch, or the independent
# alternative implementation when ALT=1. Safe to run twice.
set -eu
cd "$(dirname "$0")/.."

if [ "${ALT:-0}" = "1" ]; then
  PATCH="solution/alt_impl.patch"
  MARKER="alt"
else
  PATCH="solution/reference.patch"
  MARKER="reference"
fi

if [ -f .solution_applied ]; then
  APPLIED="$(cat .solution_applied)"
  if [ "$APPLIED" = "$MARKER" ]; then
    echo "solution '$MARKER' already applied; nothing to do"
    exit 0
  fi
  echo "a different solution ('$APPLIED') is already applied;" >&2
  echo "start from a fresh starter tree to apply '$MARKER'" >&2
  exit 1
fi

if command -v git >/dev/null 2>&1 && git rev-parse --git-dir >/dev/null 2>&1; then
  git apply "$PATCH"
else
  python3 solution/apply_patch.py "$PATCH"
fi

printf '%s' "$MARKER" > .solution_applied
echo "applied $PATCH"
