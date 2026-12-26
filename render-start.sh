#!/usr/bin/env bash
set -euo pipefail

python -m alembic upgrade head
python -m app.seed_interview

# Render stops the whole container when the free web service spins down.
# Stop both processes together and let Render restart if either exits.
pids=()
stop_children() {
    if ((${#pids[@]})); then
        kill -TERM "${pids[@]}" 2>/dev/null || true
        wait "${pids[@]}" 2>/dev/null || true
    fi
}

trap 'exit 0' TERM INT
trap stop_children EXIT

python -m app.document_worker &
pids+=("$!")
python -m uvicorn app.render_web:app --host 0.0.0.0 --port "${PORT:-10000}" --proxy-headers &
pids+=("$!")

if wait -n "${pids[@]}"; then
    printf '%s\n' 'A required Company Brain process exited.' >&2
    exit 1
else
    exit "$?"
fi
