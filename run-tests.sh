#!/usr/bin/env bash
# One-command test run: creates .venv + installs deps if needed, then runs
# the end-to-end workflow test (temp DB, local target server, fake SMTP sink).
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
exec .venv/bin/python tests/test_workflow.py
