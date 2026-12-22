#!/bin/sh
# Run the local security scanners and write docs/security/scan-results.md. The work is in scan.py.
#   sh scripts/security/scan.sh [--trivy-db] [--out FILE]
set -eu
cd "$(dirname "$0")/../.."
for python in .venv/bin/python .venv/Scripts/python.exe; do
  if [ -x "$python" ]; then
    exec "$python" scripts/security/scan.py "$@"
  fi
done
echo "No environment in .venv. Create it from requirements/dev.txt first." >&2
exit 1
