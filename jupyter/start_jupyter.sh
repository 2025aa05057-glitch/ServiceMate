#!/usr/bin/env bash
# Start Jupyter for the ServiceMate demo notebook (does not change app code).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
# shellcheck disable=SC1091
source "$ROOT/venv/bin/activate"
exec jupyter notebook "$ROOT/jupyter/ServiceMate_Demo.ipynb"
