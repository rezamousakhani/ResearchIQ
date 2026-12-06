#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ -z "${PORT:-}" ]]; then
    printf 'Render did not provide PORT; cannot start Streamlit.\n' >&2
    exit 1
fi

export API_HOST=127.0.0.1
export API_PORT=8000
export API_BASE_URL=http://127.0.0.1:8000

BACKEND_PID=""
FRONTEND_PID=""

stop_children() {
    local pid
    local tick
    local -a active_pids=()

    trap - TERM INT

    while IFS= read -r pid; do
        [[ -n "$pid" ]] && kill -TERM "$pid" 2>/dev/null || true
    done < <(jobs -pr)

    for ((tick = 0; tick < 10; tick++)); do
        mapfile -t active_pids < <(jobs -pr)
        ((${#active_pids[@]} == 0)) && break
        sleep 1
    done

    mapfile -t active_pids < <(jobs -pr)
    for pid in "${active_pids[@]}"; do
        kill -KILL "$pid" 2>/dev/null || true
    done

    if [[ -n "$BACKEND_PID" ]]; then
        wait "$BACKEND_PID" 2>/dev/null || true
        BACKEND_PID=""
    fi
    if [[ -n "$FRONTEND_PID" ]]; then
        wait "$FRONTEND_PID" 2>/dev/null || true
        FRONTEND_PID=""
    fi
}

handle_signal() {
    local signal="$1"
    local exit_code="$2"
    printf 'Received SIG%s; stopping ResearchIQ services.\n' "$signal" >&2
    stop_children
    exit "$exit_code"
}

trap 'handle_signal TERM 143' TERM
trap 'handle_signal INT 130' INT

python -m app &
BACKEND_PID=$!

readiness_timeout=60
deadline=$((SECONDS + readiness_timeout))
backend_ready=0

while ((SECONDS < deadline)); do
    backend_running=0
    while IFS= read -r pid; do
        if [[ "$pid" == "$BACKEND_PID" ]]; then
            backend_running=1
            break
        fi
    done < <(jobs -pr)

    if ((backend_running == 0)); then
        if wait "$BACKEND_PID"; then
            backend_status=0
        else
            backend_status=$?
        fi
        BACKEND_PID=""
        printf 'FastAPI exited before becoming ready (status %s).\n' \
            "$backend_status" >&2
        exit 1
    fi

    if python -c \
        'import urllib.request; response = urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=1); raise SystemExit(0 if response.status == 200 else 1)' \
        >/dev/null 2>&1; then
        backend_ready=1
        break
    fi
    sleep 1
done

if ((backend_ready == 0)); then
    printf 'FastAPI did not return HTTP 200 from /health within %s seconds.\n' \
        "$readiness_timeout" >&2
    stop_children
    exit 1
fi

streamlit run frontend/app.py \
    --server.address 0.0.0.0 \
    --server.port "$PORT" \
    --server.headless true &
FRONTEND_PID=$!

set +e
wait -n "$BACKEND_PID" "$FRONTEND_PID"
service_status=$?
set -e

backend_running=0
frontend_running=0
while IFS= read -r pid; do
    [[ "$pid" == "$BACKEND_PID" ]] && backend_running=1
    [[ "$pid" == "$FRONTEND_PID" ]] && frontend_running=1
done < <(jobs -pr)

if ((backend_running == 0)); then
    BACKEND_PID=""
fi
if ((frontend_running == 0)); then
    FRONTEND_PID=""
fi

printf 'A ResearchIQ service process exited (status %s); stopping its peer.\n' \
    "$service_status" >&2
stop_children

if ((service_status == 0)); then
    exit 1
fi
exit "$service_status"
