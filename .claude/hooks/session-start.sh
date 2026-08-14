#!/bin/bash
set -euo pipefail

cd "$CLAUDE_PROJECT_DIR"

python3 -m pip install --quiet --disable-pip-version-check -e ".[dev]"
