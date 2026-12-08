#!/bin/sh
# Results scripts: aggregate numbers, printed only (nothing saved). Results stay in the TRE: do not screenshot.
cd "$(dirname "$0")" || exit 1
for s in inventory garmin_eda sdk_coverage byod_sleep_eda garmin_sleep_eda sample_completeness survey_eda sleep_sources; do
  echo "== $s"
  python3 "$s.py"
done
