#!/usr/bin/env bash
set -euo pipefail

# One-click launch with a zero-deploy public HTTPS share/install link.
cd "$(dirname "$0")"

if [[ -d .venv ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

exec ./run_offline.sh --share
