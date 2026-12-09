#!/bin/sh
# Spain (GLUCO_CGM) sleep: structure check, then Josip's analyses. Aggregates only, printed (nothing saved).
# Settings (optional): SPAIN_ROOT, SPAIN_GARMIN, SPAIN_T1, SPAIN_SPO2=api|sdk|auto, SPAIN_SLEEP_COLS="col1,col2"
cd "$(dirname "$0")" || exit 1
for s in spain_check spain_sleep; do
  echo "== $s"
  python3 "$s.py"
done
