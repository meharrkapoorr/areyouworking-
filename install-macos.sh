#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "This installer targets macOS. See README.md for development commands." >&2
    exit 1
fi

python_bin="${LOCKIN_PYTHON:-python3.11}"
if ! command -v "$python_bin" >/dev/null 2>&1; then
    echo "Install Python 3.11 from python.org, then rerun this script." >&2
    exit 1
fi

"$python_bin" - <<'PY'
import platform
import sys

if sys.version_info[:2] != (3, 11):
    sys.exit("Use Python 3.11. Set LOCKIN_PYTHON to its executable if needed.")
if int(platform.mac_ver()[0].split(".")[0]) < 13:
    sys.exit("LOCK IN requires macOS 13 or newer for the supplied OpenCV wheels.")
if platform.machine() not in ("arm64", "x86_64"):
    sys.exit("LOCK IN supports arm64 and x86_64 Macs.")
PY

if [[ -x .venv/bin/python ]]; then
    .venv/bin/python -c 'import sys; sys.exit(sys.version_info[:2] != (3, 11))' || {
        echo "Rename the existing .venv directory, then rerun the installer." >&2
        exit 1
    }
else
    "$python_bin" -m venv .venv
fi
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
.venv/bin/python -m pip check
.venv/bin/python -m lockin.assets
.venv/bin/python -m lockin.verify
printf '\nLOCK IN is ready. Launch with ./lock-in\n'
