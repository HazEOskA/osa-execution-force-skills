#!/bin/bash
# SessionStart: advisory environment health check.
#
# This hook is deliberately NOT what makes the environment usable, and NOT
# what activates OSA enforcement. Both of those belong to
# claude_hooks/install_osa_enforcement.py, which prepares and verifies the
# environment *before* it writes settings.json -- because once PreToolUse is
# live it denies `pip install`, so an environment prepared only after
# activation can never be repaired from inside the session.
#
# What this hook does: reuse the installer's own preflight (one source of
# truth, no duplicated interpreter logic) to report health, and best-effort
# prepare a plain development session that was never put through the
# installer. It always exits 0: a failing health check must surface as a
# message, never as an active-but-broken installation or a wedged session.

set -uo pipefail

cd "$CLAUDE_PROJECT_DIR" || exit 0

BOOTSTRAP="$CLAUDE_PROJECT_DIR/claude_hooks/osa_bootstrap.py"
if [ ! -f "$BOOTSTRAP" ]; then
  echo "OSA session-start: $BOOTSTRAP not found; skipping health check."
  exit 0
fi

# osa_bootstrap is stdlib-only precisely so it can run before any project
# dependency is guaranteed to exist. A PATH entry can still be a broken OS
# alias (notably WindowsApps/python3), so probe execution rather than trusting
# command discovery alone.
BOOTSTRAP_PYTHON=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 \
    && "$candidate" -c "import sys" >/dev/null 2>&1; then
    BOOTSTRAP_PYTHON="$candidate"
    break
  fi
done

if [ -z "$BOOTSTRAP_PYTHON" ]; then
  echo "OSA session-start: environment is NOT healthy: no callable bootstrap Python found."
  exit 0
fi

"$BOOTSTRAP_PYTHON" - "$CLAUDE_PROJECT_DIR" <<'PY'
import sys
from pathlib import Path

project = Path(sys.argv[1])
sys.path.insert(0, str(project / "claude_hooks"))

import osa_bootstrap  # noqa: E402

result = osa_bootstrap.prepare_environment()
for action in result.actions:
    print(f"OSA session-start: {action}")
if result.ok:
    print(f"OSA session-start: environment healthy ({result.interpreter})")
    raise SystemExit(0)

print("OSA session-start: environment is NOT healthy:")
for problem in result.problems:
    print(f"  - {problem}")
print(
    "OSA session-start: this hook is advisory only. Run "
    "`<compatible-python> claude_hooks/install_osa_enforcement.py install` to prepare the "
    "environment and activate enforcement; enforcement will refuse to activate until the "
    "preflight passes."
)
PY

exit 0
