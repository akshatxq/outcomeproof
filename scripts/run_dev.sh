#!/usr/bin/env bash
# OutcomeProof Full Stack Local Development Runner with Safe PID Cleanup
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="${ROOT_DIR}/backend"
FRONTEND_DIR="${ROOT_DIR}/frontend"
VENV_BIN="${ROOT_DIR}/.venv/bin"

CHILD_PIDS=()

cleanup() {
    local exit_code=$?
    trap - SIGINT SIGTERM EXIT
    echo ""
    echo "Stopping OutcomeProof child processes: ${CHILD_PIDS[*]:-none}..."

    for pid in "${CHILD_PIDS[@]:-}"; do
        if [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null; then
            kill -TERM "${pid}" 2>/dev/null || true
        fi
    done

    # Allow graceful drain, then force terminate if still running
    for pid in "${CHILD_PIDS[@]:-}"; do
        if [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null; then
            for _ in {1..10}; do
                if ! kill -0 "${pid}" 2>/dev/null; then break; fi
                sleep 0.1
            done
            if kill -0 "${pid}" 2>/dev/null; then
                kill -KILL "${pid}" 2>/dev/null || true
            fi
            wait "${pid}" 2>/dev/null || true
        fi
    done

    echo "All child processes stopped cleanly."
    exit "${exit_code}"
}

trap cleanup SIGINT SIGTERM EXIT

start_child() {
    local name="$1"
    shift
    echo "-> Starting ${name}..."
    "$@" &
    local pid=$!
    CHILD_PIDS+=("${pid}")
    # Verify child didn't immediately crash
    sleep 0.2
    if ! kill -0 "${pid}" 2>/dev/null; then
        echo "Error: ${name} failed to start (PID: ${pid})" >&2
        exit 1
    fi
}

echo "=========================================================="
echo " Starting OutcomeProof Complete Development Stack"
echo "=========================================================="

start_child "Mock Payment API (Port 8010)" \
    bash -c "cd '${BACKEND_DIR}' && '${VENV_BIN}/python' -m uvicorn app.mock_services.payment.app:payment_app --port 8010 --log-level warning"

start_child "Mock Order API (Port 8011)" \
    bash -c "cd '${BACKEND_DIR}' && '${VENV_BIN}/python' -m uvicorn app.mock_services.order.app:order_app --port 8011 --log-level warning"

start_child "Backend API (Port 8000)" \
    bash -c "cd '${BACKEND_DIR}' && '${VENV_BIN}/python' -m uvicorn app.main:app --port 8000 --log-level info"

start_child "Worker Daemon" \
    bash -c "cd '${BACKEND_DIR}' && '${VENV_BIN}/python' -m app.workers.daemon"

start_child "Vite Frontend (Port 5173)" \
    bash -c "cd '${FRONTEND_DIR}' && npm run dev"

echo "=========================================================="
echo " All services running. Press Ctrl+C to stop."
echo "=========================================================="

# Wait for children
wait
