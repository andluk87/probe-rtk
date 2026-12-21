#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-}" in
  ""|--check) ;;
  *) echo "Использование: $0 [--check]" >&2; exit 2 ;;
esac
git pull --ff-only origin main
exec python3 tools/update-probe.py --all "$@"
