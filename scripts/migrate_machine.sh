#!/usr/bin/env bash
# migrate_machine.sh — Pack everything needed to run Forven on a new machine.
#
# Usage:
#   bash scripts/migrate_machine.sh [output_dir]
#
# What it bundles:
#   1. ~/.forven/          — DB, ChromaDB brain, auth, workspace
#   2. forven/data/        — all OHLCV + derivatives parquet files
#   3. forven/ codebase    — excluding .venv, __pycache__, .tmp
#
# What to do on the new machine:
#   1. scp / rsync the output tarball over
#   2. tar -xzf forven_migration_<date>.tar.gz -C ~
#   3. cd ~/forven_migration/forven
#   4. python3 -m venv .venv && source .venv/bin/activate
#   5. pip install -e ".[all]"   (or pip install -r requirements.txt)
#   6. cp -r ~/forven_migration/dot_forven ~/.forven
#   7. Set env vars: FORVEN_EXECUTION_MODE=paper FORVEN_ALLOW_MAINNET=0 START_BOT=0
#   8. Start backend normally

set -euo pipefail

FORVEN_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DOT_FORVEN="$HOME/.forven"
OUTPUT_DIR="${1:-$HOME/forven_export}"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
BUNDLE_NAME="forven_migration_${TIMESTAMP}"
BUNDLE_DIR="${OUTPUT_DIR}/${BUNDLE_NAME}"

echo "=== Forven Migration Packer ==="
echo "Source codebase : $FORVEN_DIR"
echo "Source dot-dir  : $DOT_FORVEN"
echo "Output          : $BUNDLE_DIR"
echo ""

mkdir -p "$BUNDLE_DIR"

# ── 1. Forven codebase (no venv, no cache, no tmp) ──────────────────────────
echo "[1/3] Copying codebase..."
rsync -a \
  --exclude='.venv' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='.tmp' \
  --exclude='*.egg-info' \
  --exclude='.git' \
  "$FORVEN_DIR/" "$BUNDLE_DIR/forven/"

echo "      done — $(du -sh "$BUNDLE_DIR/forven" | cut -f1)"

# ── 2. ~/.forven — DB, brain, auth ──────────────────────────────────────────
echo "[2/3] Copying ~/.forven..."
rsync -a \
  --exclude='daemon.lock' \
  --exclude='api_runtime_worker.lock' \
  --exclude='bot.lock' \
  "$DOT_FORVEN/" "$BUNDLE_DIR/dot_forven/"

echo "      done — $(du -sh "$BUNDLE_DIR/dot_forven" | cut -f1)"

# ── 3. Manifest ──────────────────────────────────────────────────────────────
echo "[3/3] Writing manifest..."
cat > "$BUNDLE_DIR/MANIFEST.txt" <<EOF
Forven Migration Bundle
Created : $(date -u +"%Y-%m-%d %H:%M:%S UTC")
Source  : $(hostname)

Contents:
  forven/          — application codebase + data/
  dot_forven/      — ~/.forven (DB, ChromaDB, auth, workspace)

Restore steps on new machine:
  1. Copy this folder to new machine (scp -r or rsync)
  2. cp -r dot_forven ~/.forven
  3. mv forven ~/trade/forven        (or any path you prefer)
  4. cd ~/trade/forven
  5. python3 -m venv .venv && source .venv/bin/activate
  6. pip install -e ".[all]"
  7. export FORVEN_EXECUTION_MODE=paper
     export FORVEN_ALLOW_MAINNET=0
     export START_BOT=0
  8. Start Forven normally

DB path           : dot_forven/forven.db ($(du -sh "$DOT_FORVEN/forven.db" 2>/dev/null | cut -f1))
OHLCV parquet     : forven/data/ohlcv/   ($(du -sh "$FORVEN_DIR/data/ohlcv" 2>/dev/null | cut -f1))
Total bundle size : $(du -sh "$BUNDLE_DIR" | cut -f1)
EOF

echo ""
echo "=== Bundle ready: $BUNDLE_DIR ==="
echo "    Size: $(du -sh "$BUNDLE_DIR" | cut -f1)"
echo ""
echo "To compress for transfer:"
echo "  tar -czf ${BUNDLE_NAME}.tar.gz -C \"$OUTPUT_DIR\" \"$BUNDLE_NAME\""
echo ""
echo "To transfer to new machine:"
echo "  scp ${BUNDLE_NAME}.tar.gz user@newmachine:~/"
