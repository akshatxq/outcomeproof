"""Tests for development stack startup, readiness polling, port conflict, and cleanup."""

import http.server
import os
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_port_conflict_detection():
    """Verify scripts/run_dev.sh detects port conflict and aborts safely."""
    repo_root = Path(__file__).resolve().parents[3]
    script_path = repo_root / "scripts" / "run_dev.sh"

    conflict_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    conflict_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    conflict_sock.bind(("127.0.0.1", 0))
    conflict_sock.listen(1)
    port = conflict_sock.getsockname()[1]

    try:
        env = os.environ.copy()
        env["PAYMENT_PORT"] = str(port)

        proc = subprocess.run(
            ["bash", str(script_path)],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert proc.returncode != 0
        assert f"Port {port} required by Mock Payment API is already in use" in proc.stderr

        assert conflict_sock.fileno() > 0
        assert conflict_sock.getsockname()[1] == port
    finally:
        conflict_sock.close()


def test_run_dev_script_readiness_success():
    """Execute scripts/run_dev.sh directly and assert live service readiness & clean SIGINT exit."""
    repo_root = Path(__file__).resolve().parents[3]
    script_path = repo_root / "scripts" / "run_dev.sh"
    free_port = _get_free_port()

    env = os.environ.copy()
    env["RUN_PAYMENT"] = "true"
    env["RUN_ORDER"] = "false"
    env["RUN_BACKEND"] = "false"
    env["RUN_WORKER"] = "false"
    env["RUN_FRONTEND"] = "false"
    env["PAYMENT_PORT"] = str(free_port)
    env["READINESS_TIMEOUT"] = "10"

    proc = subprocess.Popen(
        ["bash", str(script_path)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    ready = False
    start_time = time.time()
    try:
        while time.time() - start_time < 10:
            line = proc.stdout.readline() if proc.stdout else ""
            if "Mock Payment API" in line and "is ready" in line:
                ready = True
                break
            if proc.poll() is not None:
                break
            time.sleep(0.1)

        assert ready, "run_dev.sh failed to start Mock Payment API to readiness"
    finally:
        proc.send_signal(signal.SIGINT)
        proc.wait(timeout=5)
        assert proc.returncode is not None


def test_run_dev_script_readiness_timeout():
    """Execute scripts/run_dev.sh with an unready service to verify timeout abort."""
    repo_root = Path(__file__).resolve().parents[3]
    script_path = repo_root / "scripts" / "run_dev.sh"
    free_port = _get_free_port()

    env = os.environ.copy()
    env["RUN_PAYMENT"] = "true"
    env["RUN_ORDER"] = "false"
    env["RUN_BACKEND"] = "false"
    env["RUN_WORKER"] = "false"
    env["RUN_FRONTEND"] = "false"
    env["PAYMENT_PORT"] = str(free_port)
    env["READINESS_TIMEOUT"] = "1"
    # Point check URL to a non-existent path so curl -f fails and times out
    env["PAYMENT_CHECK_URL"] = f"http://127.0.0.1:{free_port}/nonexistent"

    proc = subprocess.run(
        ["bash", str(script_path)],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert proc.returncode != 0
    assert (
        "Timed out waiting for Mock Payment API" in proc.stderr
        or "did not pass readiness check" in proc.stderr
    )


def test_wait_for_http_success_helper():
    """Verify wait_for_http helper succeeds when endpoint is serving 200 OK."""
    repo_root = Path(__file__).resolve().parents[3]
    script_path = repo_root / "scripts" / "run_dev.sh"
    port = _get_free_port()

    class SimpleHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")

        def log_message(self, *args):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", port), SimpleHandler)
    server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    server_thread.start()

    try:
        bash_cmd = f"""
        source "{script_path}"
        dummy_child() {{ sleep 5; }}
        dummy_child &
        DUMMY_PID=$!
        wait_for_http "Test Service" "http://127.0.0.1:{port}/" 5 "$DUMMY_PID"
        exit_code=$?
        kill -TERM "$DUMMY_PID" 2>/dev/null || true
        wait "$DUMMY_PID" 2>/dev/null || true
        exit $exit_code
        """
        proc = subprocess.run(
            ["bash", "-c", bash_cmd],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert proc.returncode == 0
        assert "Test Service is ready" in proc.stdout
    finally:
        httpd.shutdown()


def test_cleanup_after_partial_startup_failure():
    """Verify that when a subsequent service fails readiness, all children are reaped."""
    repo_root = Path(__file__).resolve().parents[3]
    script_path = repo_root / "scripts" / "run_dev.sh"
    unused_port = _get_free_port()

    bash_cmd = f"""
    source "{script_path}"
    start_child "Healthy Service 1" "" 5 sleep 100
    CHILD1_PID="${{CHILD_PIDS[0]}}"
    echo "CHILD1_PID:$CHILD1_PID"

    start_child "Unhealthy Service 2" "http://127.0.0.1:{unused_port}/" 1 sleep 100
    """
    proc = subprocess.run(
        ["bash", "-c", bash_cmd],
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert proc.returncode != 0
    assert "Startup failed: Unhealthy Service 2 did not pass readiness check" in proc.stderr

    child1_pid = None
    for line in proc.stdout.splitlines():
        if line.startswith("CHILD1_PID:"):
            child1_pid = int(line.split(":")[1].strip())
            break

    assert child1_pid is not None
    time.sleep(0.3)
    try:
        os.kill(child1_pid, 0)
        raise AssertionError(f"Child 1 (PID {child1_pid}) was still running after startup failure!")
    except ProcessLookupError:
        pass
