#!/usr/bin/env bash
# OutcomeProof Full Stack Local Development Runner with Bounded Readiness & Safe PID Cleanup
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="${BACKEND_DIR:-${ROOT_DIR}/backend}"
FRONTEND_DIR="${FRONTEND_DIR:-${ROOT_DIR}/frontend}"
VENV_BIN="${VENV_BIN:-${ROOT_DIR}/.venv/bin}"

PAYMENT_PORT="${PAYMENT_PORT:-8010}"
ORDER_PORT="${ORDER_PORT:-8011}"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"
READINESS_TIMEOUT="${READINESS_TIMEOUT:-15}"

PAYMENT_CHECK_URL="${PAYMENT_CHECK_URL:-http://127.0.0.1:${PAYMENT_PORT}/health}"
ORDER_CHECK_URL="${ORDER_CHECK_URL:-http://127.0.0.1:${ORDER_PORT}/health}"
BACKEND_CHECK_URL="${BACKEND_CHECK_URL:-http://127.0.0.1:${BACKEND_PORT}/health}"
FRONTEND_CHECK_URL="${FRONTEND_CHECK_URL:-http://127.0.0.1:${FRONTEND_PORT}/}"

ENABLE_MOCK_TEST_ENDPOINTS="${ENABLE_MOCK_TEST_ENDPOINTS:-false}"
export ENABLE_MOCK_TEST_ENDPOINTS

DATABASE_URL="${DATABASE_URL:-postgresql+psycopg://outcomeproof:outcomeproof_dev_pw@localhost:15432/outcomeproof}"
export DATABASE_URL
export MOCK_PAYMENT_URL="http://127.0.0.1:${PAYMENT_PORT}"
export MOCK_ORDER_URL="http://127.0.0.1:${ORDER_PORT}"

RUN_PAYMENT="${RUN_PAYMENT:-true}"
RUN_ORDER="${RUN_ORDER:-true}"
RUN_BACKEND="${RUN_BACKEND:-true}"
RUN_WORKER="${RUN_WORKER:-true}"
RUN_FRONTEND="${RUN_FRONTEND:-true}"

CHILD_PIDS=()
CLEANUP_DONE=0

cleanup() {
    local exit_code=$?
    if [[ "${CLEANUP_DONE}" -eq 1 ]]; then
        return
    fi
    CLEANUP_DONE=1
    trap - SIGINT SIGTERM EXIT

    if [[ ${#CHILD_PIDS[@]} -gt 0 ]]; then
        echo ""
        echo "Stopping OutcomeProof child processes: ${CHILD_PIDS[*]}..."

        for pid in "${CHILD_PIDS[@]}"; do
            if [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null; then
                kill -TERM "${pid}" 2>/dev/null || true
            fi
        done

        for pid in "${CHILD_PIDS[@]}"; do
            if [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null; then
                for _ in {1..20}; do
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
    fi
    exit "${exit_code}"
}

trap cleanup SIGINT SIGTERM EXIT

check_port() {
    local port="$1"
    local name="$2"
    if "${VENV_BIN}/python" -c "
import socket, sys
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    s.settimeout(0.3)
    if s.connect_ex(('127.0.0.1', ${port})) == 0:
        sys.exit(1)
sys.exit(0)
" 2>/dev/null; then
        return 0
    else
        echo "Error: Port ${port} required by ${name} is already in use by another process." >&2
        return 1
    fi
}

wait_for_http() {
    local name="$1"
    local url="$2"
    local max_seconds="${3:-15}"
    local pid="$4"
    local attempts=$((max_seconds * 5))

    echo "Waiting for ${name} to be ready at ${url} (timeout: ${max_seconds}s)..."
    for ((i=1; i<=attempts; i++)); do
        if ! kill -0 "${pid}" 2>/dev/null; then
            echo "Error: ${name} (PID: ${pid}) terminated prematurely." >&2
            return 1
        fi
        if curl -s -f -o /dev/null --connect-timeout 1 -m 1 "${url}" 2>/dev/null; then
            echo "-> ${name} is ready."
            return 0
        fi
        sleep 0.2
    done

    echo "Error: Timed out waiting for ${name} at ${url} after ${max_seconds}s." >&2
    return 1
}

start_child() {
    local name="$1"
    local check_url="$2"
    local timeout="$3"
    shift 3

    echo "-> Starting ${name}..."
    "$@" &
    local pid=$!
    CHILD_PIDS+=("${pid}")

    if [[ -n "${check_url}" ]]; then
        if ! wait_for_http "${name}" "${check_url}" "${timeout}" "${pid}"; then
            echo "Startup failed: ${name} did not pass readiness check." >&2
            exit 1
        fi
    else
        sleep 0.5
        if ! kill -0 "${pid}" 2>/dev/null; then
            echo "Error: ${name} (PID: ${pid}) failed to start." >&2
            exit 1
        fi
        echo "-> ${name} is running (PID: ${pid})."
    fi
}

main() {
    echo "=========================================================="
    echo " Starting OutcomeProof Complete Development Stack"
    echo "=========================================================="

    # 1. Detect port conflicts before launching services
    echo "Verifying available ports..."
    if [[ "${RUN_PAYMENT}" == "true" ]]; then
        check_port "${PAYMENT_PORT}" "Mock Payment API"
    fi
    if [[ "${RUN_ORDER}" == "true" ]]; then
        check_port "${ORDER_PORT}" "Mock Order API"
    fi
    if [[ "${RUN_BACKEND}" == "true" ]]; then
        check_port "${BACKEND_PORT}" "Backend API"
    fi
    if [[ "${RUN_FRONTEND}" == "true" ]]; then
        check_port "${FRONTEND_PORT}" "Vite Frontend"
    fi

    # 2. Ensure database schema exists
    if [[ "${RUN_BACKEND}" == "true" ]]; then
        PYTHONPATH="${BACKEND_DIR}" "${VENV_BIN}/python" -c "
import os
from sqlalchemy import create_engine
import app.db.models
from app.db.base import Base
url = os.environ.get('DATABASE_URL', 'postgresql+psycopg://outcomeproof:outcomeproof_dev_pw@localhost:15432/outcomeproof')
try:
    engine = create_engine(url)
    Base.metadata.create_all(bind=engine)
    engine.dispose()
except Exception as e:
    print(f'Database init error: {e}')
" 2>/dev/null || true
    fi

    # 3. Launch services with bounded HTTP readiness checks
    if [[ "${RUN_PAYMENT}" == "true" ]]; then
        start_child "Mock Payment API (Port ${PAYMENT_PORT})" \
            "${PAYMENT_CHECK_URL}" \
            "${READINESS_TIMEOUT}" \
            bash -c "cd '${BACKEND_DIR}' && exec '${VENV_BIN}/python' -m uvicorn app.mock_services.payment.app:payment_app --port ${PAYMENT_PORT} --log-level warning"
    fi

    if [[ "${RUN_ORDER}" == "true" ]]; then
        start_child "Mock Order API (Port ${ORDER_PORT})" \
            "${ORDER_CHECK_URL}" \
            "${READINESS_TIMEOUT}" \
            bash -c "cd '${BACKEND_DIR}' && exec '${VENV_BIN}/python' -m uvicorn app.mock_services.order.app:order_app --port ${ORDER_PORT} --log-level warning"
    fi

    if [[ "${RUN_BACKEND}" == "true" ]]; then
        start_child "Backend API (Port ${BACKEND_PORT})" \
            "${BACKEND_CHECK_URL}" \
            "${READINESS_TIMEOUT}" \
            bash -c "cd '${BACKEND_DIR}' && exec '${VENV_BIN}/python' -m uvicorn app.main:app --port ${BACKEND_PORT} --log-level info"
    fi

    if [[ "${RUN_WORKER}" == "true" ]]; then
        start_child "Worker Daemon" \
            "" \
            "${READINESS_TIMEOUT}" \
            bash -c "cd '${BACKEND_DIR}' && exec '${VENV_BIN}/python' -m app.workers.daemon"
    fi

    if [[ "${RUN_FRONTEND}" == "true" ]]; then
        start_child "Vite Frontend (Port ${FRONTEND_PORT})" \
            "${FRONTEND_CHECK_URL}" \
            "${READINESS_TIMEOUT}" \
            bash -c "cd '${FRONTEND_DIR}' && exec npm run dev -- --host 127.0.0.1 --port ${FRONTEND_PORT} --strictPort"
    fi

    echo "=========================================================="
    echo " All services running. Press Ctrl+C to stop."
    echo "=========================================================="

    wait
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    main "$@"
fi
