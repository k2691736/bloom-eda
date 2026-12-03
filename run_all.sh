#!/bin/sh
# Runs every script. Output goes to ~/bloom_eda_work/out_<date-time>/ (stays in the TRE).
# Aggregates only, but check before any egress request: min cell size 5, no individual rows.
cd "$(dirname "$0")" || exit 1
out=~/bloom_eda_work/out_$(date +%Y%m%d_%H%M)
mkdir -p "$out"
for s in inventory garmin_eda byod_sleep_eda survey_eda; do
  echo "== $s"
  python3 "$s.py" 2>&1 | tee "$out/$s.txt"
done
echo "saved in $out"
