#!/bin/sh
# Check scripts: structure only (names, layouts, linked / not linked). No data values, no counts.
cd "$(dirname "$0")" || exit 1
for s in env_check schema dictionary link_check measures questions compare_forms column_map; do
  echo "== $s"
  python3 "$s.py"
done
