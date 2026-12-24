#!/usr/bin/env bash
# 평가 동결. 사용: bash scripts/freeze_eval.sh
set -euo pipefail
cd "$(dirname "$0")/.."
python scripts/freeze_eval.py
