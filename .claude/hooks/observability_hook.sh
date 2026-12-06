#!/usr/bin/env bash
# Engineering telemetry emitter hook for Claude Code (non-blocking).
#
# Reports that an AI session is running on this branch, and sends aggregate git
# evidence about the branch to the central Engineering Delivery Observatory. It
# never reads prompts, transcripts or file contents — see
# docs/engineering-delivery-observatory.md.
#
# Three rules make this safe to run on every session and every turn:
#   1. It always exits 0. A telemetry problem must never fail a chat turn.
#   2. It runs detached and silent, so nothing is added to the session context
#      and nothing waits on the network.
#   3. It does nothing at all when the project venv is missing.
#
# Usage: observability_hook.sh {session-start|session-end|snapshot}

set -u

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
PYTHON="${PROJECT_DIR}/.venv/bin/python"
PHASE="${1:-snapshot}"

[ -x "$PYTHON" ] || exit 0

# The hook payload arrives on stdin. It is consumed here rather than inside the
# background job, which has no stdin of its own, and only session_id and model
# are ever read from it.
PAYLOAD=""
if [ ! -t 0 ]; then
  PAYLOAD="$(cat 2>/dev/null || true)"
fi

run_detached() {
  (
    cd "$PROJECT_DIR" || exit 0
    printf '%s' "$PAYLOAD" | "$PYTHON" -m observability.client.cli "$@" --quiet
  ) >/dev/null 2>&1 &
}

# Each phase names its trigger so the backend can tell an AI turn from a commit
# when it reconstructs activity windows.
case "$PHASE" in
  session-start)
    run_detached ai-session start --tool claude --stdin
    run_detached snapshot --trigger ai_session_start
    ;;
  session-end)
    run_detached ai-session end --tool claude --stdin
    run_detached snapshot --trigger ai_session_end
    ;;
  snapshot)
    run_detached snapshot --trigger ai_turn
    ;;
esac

exit 0
